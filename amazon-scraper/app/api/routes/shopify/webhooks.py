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

SHOPIFY_WEBHOOK_SECRET = os.getenv("SHOPIFY_WEBHOOK_SECRET", "")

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

    print(f"⚠️ [TESTING] HMAC verification disabled for {x_shopify_shop_domain}", flush=True)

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

        # Product dhoondo (Store ID ka check hata diya)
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

            # Ab main product ko delete karo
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

    print(f"⚠️ [TESTING] HMAC verification disabled for update webhook (Shop: {x_shopify_shop_domain})", flush=True)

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
    print(f"⚠️ [TESTING] HMAC verification disabled for {x_shopify_shop_domain}", flush=True)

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
# 4. APP SUBSCRIPTIONS UPDATE WEBHOOK (NAYAA)
# ============================================
@router.post("/app/webhooks/app-subscriptions-update")
async def shopify_app_subscriptions_update_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(None),
    x_shopify_shop_domain: str = Header(None),
    db: Session = Depends(get_db)
):
    body = await request.body()
    print(f"⚠️ [TESTING] HMAC verification disabled for subscription webhook (Shop: {x_shopify_shop_domain})", flush=True)

    try:
        payload = json.loads(body)
        print(f"📥 SUBSCRIPTION PAYLOAD: {json.dumps(payload, indent=2)}", flush=True)
        
        # Shopify subscription webhook payload check karo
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