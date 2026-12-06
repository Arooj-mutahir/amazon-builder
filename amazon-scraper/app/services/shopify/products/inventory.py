# app/services/shopify/products/inventory.py
from ..client import shopify_graphql
import uuid

async def _set_inventory_quantities(shop, access_token, quantities: list) -> dict:
    if not quantities:
        return {"updated": 0}

    updated_quantities = []
    for q in quantities:
        updated_quantities.append({
            "inventoryItemId": q.get("inventoryItemId"),
            "locationId": q.get("locationId"),
            "quantity": q.get("quantity", 0),
            "changeFromQuantity": None
        })

    idempotency_key = str(uuid.uuid4())

    # 🔥 FIX: @idempotent directive ko field ke saath lagao, mutation ke naam ke baad nahi
    mutation = """
    mutation inventorySetQuantities($input: InventorySetQuantitiesInput!, $idempotencyKey: String!) {
      inventorySetQuantities(input: $input) @idempotent(key: $idempotencyKey) {
        inventoryAdjustmentGroup { createdAt reason }
        userErrors { field message }
      }
    }
    """
    
    payload = {
        "input": {
            "name": "available",
            "reason": "correction",
            "quantities": updated_quantities,
        },
        "idempotencyKey": idempotency_key
    }
    
    result = await shopify_graphql(shop, access_token, mutation, payload)
    print(f"📊 Inventory API Response: {result}", flush=True)

    user_errors = (result.get("data", {}).get("inventorySetQuantities", {}) or {}).get("userErrors") or []
    if user_errors:
        print(f"❌ inventorySetQuantities errors: {user_errors}", flush=True)
    return {"updated": len(quantities), "errors": user_errors}