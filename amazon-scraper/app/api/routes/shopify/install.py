import asyncio
from fastapi import APIRouter, Query, Depends, Request, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel

from app.database import get_db
from app.models import ShopifyStore

from app.services.shopify_auth import (
    build_auth_url, 
    exchange_code_for_token, 
    verify_hmac
)
from app.services.shopify.locations import get_primary_location
from app.services.shopify.client import shopify_graphql

from app.worker.sync_job import sync_prices_job 

router = APIRouter()

FRONTEND_URL = "https://ingenious-caring-production-c9aed584.up.railway.app"
BACKEND_URL = "https://amazon-builder-production.up.railway.app"

class SyncRequest(BaseModel):
    store_id: int

# ============================================
# 1. INSTALL ROUTE
# ============================================
@router.get("/install")
def shopify_install(shop: str = Query(...)):
    if not shop.endswith(".myshopify.com"):
        shop = f"{shop}.myshopify.com"
    return RedirectResponse(url=build_auth_url(shop), status_code=302)


# ============================================
# 2. CALLBACK ROUTE
# ============================================
@router.get("/callback")
async def shopify_callback(
    request: Request,
    shop: str = Query(...),
    code: str = Query(...),
    hmac: str = Query(None),
    db: Session = Depends(get_db),
):
    print(f"🔄 Callback received for store: {shop}", flush=True)

    query_params = dict(request.query_params)
    if not verify_hmac(query_params):
        print(f"❌ HMAC verification failed for {shop}", flush=True)
        return HTMLResponse(content="<h1>❌ Invalid Request (HMAC Failed)</h1>", status_code=401)

    token_data = await exchange_code_for_token(shop, code)
    if not token_data or not token_data.get("access_token"):
        print(f"❌ Token exchange failed for {shop}", flush=True)
        return HTMLResponse(content="<h1>❌ Failed to get access token</h1>", status_code=400)

    access_token = token_data["access_token"]
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in")
    refresh_expires_in = token_data.get("refresh_token_expires_in")
    now = datetime.now(timezone.utc)

    location_id = None
    for attempt in range(3):
        try:
            location_id = await get_primary_location(shop, access_token)
            if location_id:
                print(f"📍 Location detected for {shop}: {location_id}", flush=True)
                break
        except Exception as e:
            print(f"⚠️ Location attempt {attempt+1} failed for {shop}: {e}", flush=True)
            await asyncio.sleep(1)

    existing = db.query(ShopifyStore).filter(ShopifyStore.shop_domain == shop).first()
    
    if existing:
        existing.access_token = access_token
        if refresh_token:
            existing.refresh_token = refresh_token
        if expires_in:
            existing.expires_at = now + timedelta(seconds=int(expires_in))
        if refresh_expires_in:
            existing.refresh_token_expires_at = now + timedelta(seconds=int(refresh_expires_in))
        if location_id:
            existing.shopify_location_id = location_id
        
        if existing.trial_ends_at and existing.trial_ends_at < now:
            existing.plan = "basic"
            existing.plan_status = "expired"
            existing.auto_sync_enabled = False
            
        db.commit()
        print(f"✅ Existing store updated: {shop}, location_id={location_id}", flush=True)
    else:
        new_store = ShopifyStore(
            shop_domain=shop,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=(now + timedelta(seconds=int(expires_in))) if expires_in else None,
            refresh_token_expires_at=(now + timedelta(seconds=int(refresh_expires_in))) if refresh_expires_in else None,
            shopify_location_id=location_id,
        )
        db.add(new_store)
        db.commit()
        print(f"✅ New store saved: {shop}, location_id={location_id}", flush=True)

    # ============================================
    # ✅ WEBHOOKS REGISTER (PRODUCTS_DELETE + PRODUCTS_UPDATE + APP_UNINSTALLED + APP_SUBSCRIPTIONS_UPDATE)
    # ============================================
       webhooks_to_register = [
        {
            "topic": "PRODUCTS_DELETE",
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/products-delete"
        },
        {
            "topic": "PRODUCTS_UPDATE",
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/products-update"
        },
        {
            "topic": "APP_UNINSTALLED",
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/app-uninstalled"
        },
        {
            "topic": "APP_SUBSCRIPTIONS_UPDATE",
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/app-subscriptions-update"
        },
        {
            "topic": "CUSTOMERS_DATA_REQUEST",  # 🔥 GDPR
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/customers-data-request"
        },
        {
            "topic": "CUSTOMERS_REDACT",  # 🔥 GDPR
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/customers-redact"
        },
        {
            "topic": "SHOP_REDACT",  # 🔥 GDPR
            "address": f"{BACKEND_URL}/api/shopify/app/webhooks/shop-redact"
        }
    ]

    webhook_mutation = """
    mutation webhookSubscriptionCreate($topic: WebhookSubscriptionTopic!, $webhookSubscription: WebhookSubscriptionInput!) {
      webhookSubscriptionCreate(topic: $topic, webhookSubscription: $webhookSubscription) {
        webhookSubscription { id }
        userErrors { field message }
      }
    }
    """

    for webhook in webhooks_to_register:
        try:
            variables = {
                "topic": webhook["topic"],
                "webhookSubscription": {
                    "callbackUrl": webhook["address"],
                    "format": "JSON"
                }
            }
            
            webhook_res = await shopify_graphql(shop, access_token, webhook_mutation, variables)
            
            if webhook_res and "errors" in webhook_res:
                print(f"⚠️ Webhook {webhook['topic']} registration failed: {webhook_res['errors']}", flush=True)
            else:
                user_errors = webhook_res.get("data", {}).get("webhookSubscriptionCreate", {}).get("userErrors", [])
                if user_errors:
                    print(f"⚠️ Webhook {webhook['topic']} user errors: {user_errors}", flush=True)
                else:
                    print(f"✅ Webhook {webhook['topic']} registered for {shop}", flush=True)
                    
        except Exception as e:
            print(f"⚠️ Webhook {webhook['topic']} registration exception: {e}", flush=True)

    host = request.query_params.get("host", "")
    params = f"shop={shop}"
    if host:
        params += f"&host={host}"

    redirect_url = f"{FRONTEND_URL}?{params}"
    print(f"🚀 Redirecting to frontend: {redirect_url}", flush=True)
    
    return RedirectResponse(url=redirect_url, status_code=302)


# ============================================
# 3. MANUAL SYNC TRIGGER
# ============================================
@router.post("/trigger-sync")
async def trigger_manual_sync(
    payload: SyncRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    store_id = payload.store_id
    store = db.query(ShopifyStore).filter(ShopifyStore.id == store_id).first()
    if not store:
        raise HTTPException(status_code=404, detail="Store not found.")

    print(f"🚀 [MANUAL TRIGGER] Sync job started for Store ID: {store_id} ({store.shop_domain})", flush=True)

    try:
        await sync_prices_job(store_id=store_id)
        print(f"✅ [MANUAL TRIGGER] Sync completed for store {store_id}", flush=True)
    except Exception as e:
        print(f"❌ [MANUAL TRIGGER] Sync failed: {e}", flush=True)
        import traceback
        traceback.print_exc()

    return {"status": "success", "message": f"Sync completed for store ID {store_id}.", "store_domain": store.shop_domain}