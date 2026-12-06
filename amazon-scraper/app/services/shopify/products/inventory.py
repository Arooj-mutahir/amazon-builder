# app/services/shopify/products/inventory.py
from ..client import shopify_graphql
import uuid  # 🔥 Unique key generate karne ke liye

async def _set_inventory_quantities(shop, access_token, quantities: list) -> dict:
    if not quantities:
        return {"updated": 0}

    # 🔥 Har quantity object mein changeFromQuantity: None add karo
    updated_quantities = []
    for q in quantities:
        updated_quantities.append({
            "inventoryItemId": q.get("inventoryItemId"),
            "locationId": q.get("locationId"),
            "quantity": q.get("quantity", 0),
            "changeFromQuantity": None
        })

    # 🔥 @idempotent directive ke liye unique key banao
    idempotency_key = str(uuid.uuid4())

    # 🔥 Mutation mein @idempotent(key: $idempotencyKey) add karo
    mutation = """
    mutation inventorySetQuantities($input: InventorySetQuantitiesInput!, $idempotencyKey: String!) @idempotent(key: $idempotencyKey) {
      inventorySetQuantities(input: $input) {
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
        "idempotencyKey": idempotency_key  # 🔥 Pass the key
    }
    
    result = await shopify_graphql(shop, access_token, mutation, payload)
    print(f"📊 Inventory API Response: {result}", flush=True)

    user_errors = (result.get("data", {}).get("inventorySetQuantities", {}) or {}).get("userErrors") or []
    if user_errors:
        print(f"❌ inventorySetQuantities errors: {user_errors}", flush=True)
    return {"updated": len(quantities), "errors": user_errors}