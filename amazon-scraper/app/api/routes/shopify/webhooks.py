# app/api/routes/shopify/webhooks.py
from fastapi import APIRouter, Request, Header, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Product, ShopifyStore
import hmac
import hashlib
import os
import json
import base64
from datetime import datetime, timedelta

router = APIRouter()

# 🔥 Use API Secret for HMAC verification
SHOPIFY_API_SECRET = os.getenv("SHOPIFY_API_SECRET", "")

def verify_webhook_hmac(body: bytes, hmac_header: str) -> bool:
    """Shopify Webhook HMAC verify karo (Base64 format)."""
    if not SHOPIFY_API_SECRET:
        print("❌ SHOPIFY_API_SECRET is not set!", flush=True)
        return False
    if not hmac_header:
        print("❌ Missing HMAC header!", flush=True)
        return False
        
    computed = base64.b64encode(
        hmac.new(
            SHOPIFY_API_SECRET.encode('utf-8'),
            body,
            hashlib.sha256
        ).digest()
    ).decode('utf-8')
    
    return hmac.compare_digest(computed, hmac_header)

# ============================================
# 1. PRODUCT DELETE WEBHOOK
# ============================================
@router.post("/app/webhooks/products-delete")
async def shopify_product_delete_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    x_shopify_shop_domain: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()

    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        print(f"❌ Invalid HMAC for products-delete (Shop: {x_shopify_shop_domain})", flush=True)
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    
    print(f"✅ HMAC Verified for products-delete (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        payload = json.loads(body)
        raw_id = payload.get("id")
        if not raw_id:
            return {"status": "ignored", "message": "No product ID"}
        shopify_product_id = str(raw_id)
        gid_format = f"gid://shopify/Product/{shopify_product_id}"
    except Exception as e:
        print(f"❌ Error parsing JSON: {e}", flush=True)
        return {"status": "ignored"}

    print(f"🗑️ Shopify Webhook: Product Deleted {shopify_product_id} (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        store = db.query(ShopifyStore).filter(ShopifyStore.shop_domain == x_shopify_shop_domain).first()
        if not store:
            return {"status": "ignored", "message": "Store not found"}

        product_to_delete = db.query(Product).filter(
            Product.shopify_product_id == gid_format
        ).first()

        if not product_to_delete:
            product_to_delete = db.query(Product).filter(
                Product.shopify_product_id == shopify_product_id
            ).first()

        if not product_to_delete:
            product_to_delete = db.query(Product).filter(
                Product.shopify_product_id.like(f"%{shopify_product_id}%")
            ).first()

        if product_to_delete:
            deleted_count = 0
            
            print(f"   🔍 Product mila (ASIN: {product_to_delete.asin}, is_variation: {product_to_delete.is_variation}). Ab variations delete kar rahe hain...", flush=True)
            
            variations = db.query(Product).filter(
                Product.parent_asin == product_to_delete.asin,
                Product.is_variation == True
            ).all()
            
            print(f"   🔎 DEBUG: Total {len(variations)} child variations mile.", flush=True)

            for var in variations:
                print(f"      🗑️ Deleting variation: {var.asin} (ID: {var.id})", flush=True)
                db.delete(var)
                deleted_count += 1

            db.delete(product_to_delete)
            deleted_count += 1
            db.commit()
            
            print(f"✅ Database se total {deleted_count} products delete ho gaye (Parent + Variations): {shopify_product_id}", flush=True)
        else:
            print(f"⚠️ Product DB mein nahi mila: {shopify_product_id}", flush=True)

        return {"status": "success"}

    except Exception as e:
        db.rollback()
        print(f"❌ Error deleting product from DB: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ============================================
# 2. PRODUCT UPDATE WEBHOOK
# ============================================
@router.post("/app/webhooks/products-update")
async def shopify_product_update_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    x_shopify_shop_domain: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()

    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        print(f"❌ Invalid HMAC for products-update (Shop: {x_shopify_shop_domain})", flush=True)
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    
    print(f"✅ HMAC Verified for products-update (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        payload = json.loads(body)
        raw_id = payload.get("id")
        if not raw_id:
            return {"status": "ignored", "message": "No product ID"}
        
        shopify_product_id = str(raw_id)
        gid_format = f"gid://shopify/Product/{shopify_product_id}"
        
        variants = payload.get("variants", [])
        
    except Exception as e:
        print(f"❌ Error parsing JSON: {e}", flush=True)
        return {"status": "ignored"}

    print(f"📝 Shopify Webhook: Product Updated {shopify_product_id} (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        store = db.query(ShopifyStore).filter(ShopifyStore.shop_domain == x_shopify_shop_domain).first()
        if not store:
            return {"status": "ignored", "message": "Store not found"}

        product = db.query(Product).filter(
            Product.shopify_product_id == gid_format
        ).first()
        
        if not product:
            product = db.query(Product).filter(
                Product.shopify_product_id == shopify_product_id
            ).first()
            
        if not product:
            print(f"⚠️ Product DB mein nahi mila: {shopify_product_id}", flush=True)
            return {"status": "ignored", "message": "Product not found in DB"}

        updated_count = 0

        for var in variants:
            shopify_variant_id = str(var.get("id"))
            new_price = var.get("price")
            sku = var.get("sku")
            
            if not new_price:
                continue
            
            variant_product = None
            
            if hasattr(Product, 'shopify_variant_id'):
                variant_product = db.query(Product).filter(
                    Product.shopify_variant_id == shopify_variant_id
                ).first()
            
            if not variant_product and sku:
                variant_product = db.query(Product).filter(
                    Product.asin == sku
                ).first()
            
            if variant_product:
                variant_product.price = float(new_price)
                updated_count += 1
                print(f"   ✅ Updated Variant {shopify_variant_id} (SKU: {sku}) price to {new_price}", flush=True)
            else:
                print(f"   ⚠️ Variant not found in DB: {shopify_variant_id} (SKU: {sku})", flush=True)
        
        if updated_count == 0 and variants:
            product.price = float(variants[0].get("price", product.price))
            updated_count += 1
            print(f"   ✅ Fallback: Updated Parent Product price to {product.price}", flush=True)

        db.commit()
        print(f"✅ Total {updated_count} prices updated in DB for product {shopify_product_id}", flush=True)
        
        return {"status": "success"}

    except Exception as e:
        db.rollback()
        print(f"❌ Error updating product price: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ============================================
# 3. APP UNINSTALLED WEBHOOK
# ============================================
@router.post("/app/webhooks/app-uninstalled")
async def shopify_app_uninstalled_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    x_shopify_shop_domain: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()

    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        print(f"❌ Invalid HMAC for app-uninstalled (Shop: {x_shopify_shop_domain})", flush=True)
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    
    print(f"✅ HMAC Verified for app-uninstalled (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        payload = json.loads(body)
        shop_domain = payload.get("domain") or payload.get("myshopify_domain") or x_shopify_shop_domain
    except Exception as e:
        print(f"❌ Error parsing Uninstall JSON: {e}", flush=True)
        return {"status": "ignored"}

    print(f"🛑 Shopify Webhook: App Uninstalled (Shop: {shop_domain})", flush=True)

    try:
        store = db.query(ShopifyStore).filter(ShopifyStore.shop_domain == shop_domain).first()
        
        if store:
            store.access_token = None
            store.refresh_token = None
            store.expires_at = None
            store.refresh_token_expires_at = None
            
            store.plan = "basic"
            store.plan_status = "active"
            store.plan_expires_at = None
            store.auto_sync_enabled = False
            
            store.default_extra_percent = 0.0
            store.default_tax_rate = 0.0
            store.default_compare_price_markup = 0.0

            db.commit()
            print(f"✅ Store '{shop_domain}' uninstalled. Plan reset to BASIC.", flush=True)
        else:
            print(f"⚠️ Store DB mein nahi mila: {shop_domain}", flush=True)

        return {"status": "success"}

    except Exception as e:
        db.rollback()
        print(f"❌ Error handling app uninstall: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ============================================
# 4. APP SUBSCRIPTIONS UPDATE WEBHOOK
# ============================================
@router.post("/app/webhooks/app-subscriptions-update")
async def shopify_app_subscriptions_update_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    x_shopify_shop_domain: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()

    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        print(f"❌ Invalid HMAC for subscription webhook (Shop: {x_shopify_shop_domain})", flush=True)
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    
    print(f"✅ HMAC Verified for subscription webhook (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        payload = json.loads(body)
        print(f"📥 SUBSCRIPTION PAYLOAD: {json.dumps(payload, indent=2)}", flush=True)
        
        app_subscription = payload.get("app_subscription", {})
        status = app_subscription.get("status")
        name = app_subscription.get("name")
        
        print(f"📦 Subscription: Status={status}, Name={name}", flush=True)
        
        store = db.query(ShopifyStore).filter(ShopifyStore.shop_domain == x_shopify_shop_domain).first()
        if not store:
            return {"status": "ignored", "message": "Store not found"}

        if status == "ACTIVE":
            store.plan = "advance"
            store.plan_status = "active"
            store.plan_expires_at = datetime.utcnow() + timedelta(days=30)
            store.auto_sync_enabled = True
            print(f"✅ Store {x_shopify_shop_domain} upgraded to ADVANCE", flush=True)
        elif status in ["CANCELLED", "EXPIRED", "DECLINED"]:
            store.plan = "basic"
            store.plan_status = "active"
            store.plan_expires_at = None
            store.auto_sync_enabled = False
            print(f"✅ Store {x_shopify_shop_domain} downgraded to BASIC", flush=True)
        
        db.commit()
        return {"status": "success"}

    except Exception as e:
        db.rollback()
        print(f"❌ Error handling subscription webhook: {e}", flush=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ============================================
# 5. GDPR COMPLIANCE WEBHOOKS
# ============================================
@router.post("/app/webhooks/customers-data-request")
async def shopify_customers_data_request_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()
    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    print("📋 GDPR: Customers data request received", flush=True)
    return {"status": "success"}

@router.post("/app/webhooks/customers-redact")
async def shopify_customers_redact_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()
    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    print("📋 GDPR: Customers redact received", flush=True)
    return {"status": "success"}

@router.post("/app/webhooks/shop-redact")
async def shopify_shop_redact_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()
    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    print("📋 GDPR: Shop redact received", flush=True)
    return {"status": "success"}


    # ============================================
# 6. GENERIC WEBHOOK ENDPOINT (For HMAC Verification Check)
# ============================================
@router.post("/app/webhooks")
async def shopify_generic_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    db: Session = Depends(get_db)
):
    """
    Shopify ke automated check ke liye generic endpoint.
    Yeh sirf HMAC verify karke 200 OK return karta hai.
    """
    body = await request.body()

    if not verify_webhook_hmac(body, x_shopify_hmac_sha256):
        print(f"❌ Generic webhook: Invalid HMAC", flush=True)
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    
    print(f"✅ Generic webhook: HMAC Verified", flush=True)
    return {"status": "success"}