// src/hooks/usePlan.js
import { useEffect, useState, useCallback } from "react";
import axios from "axios";

const BACKEND_URL = "https://nozama-import-automate.duckdns.org";
const API_URL = `${BACKEND_URL}/api/shopify`;

const FALLBACK = {
  plan: "basic",
  status: "active",
  features: {
    manual_sync: false, 
    auto_sync: false, 
    extra_pricing: false,
  },
  // 🔥 NAYA: Trial & Limit fallbacks
  daysLeftInTrial: 0,
  productCount: 0,
  productLimit: 1000,
};

export function usePlan(shopOverride = '') {
  const [data, setData] = useState(FALLBACK);
  const [loading, setLoading] = useState(true);

  const resolveShop = useCallback((explicitShop = '') => {
    if (explicitShop) return explicitShop;
    const urlParams = new URLSearchParams(window.location.search);
    return (
      urlParams.get('shop') ||
      window.shopify?.config?.shop ||
      localStorage.getItem('shopify_shop_domain') ||
      ''
    );
  }, []);

  const refresh = useCallback(async (showLoader = false, explicitShop = '') => {
    if (showLoader) setLoading(true);

    try {
      const shop = resolveShop(explicitShop || shopOverride);

      if (!shop) {
        console.warn("Shop domain not found yet, using fallback basic plan.");
        setData(FALLBACK);
        return;
      }

      const res = await axios.get(`${API_URL}/stores/by-shop?shop=${encodeURIComponent(shop)}`);
      const storeData = res.data || {};
      
      setData({
        plan: (storeData.plan || "basic").toLowerCase(), 
        status: (storeData.plan_status || "active").toLowerCase(), 
        features: {
          manual_sync: (storeData.plan || "").toLowerCase() === "advance",
          auto_sync: (storeData.plan || "").toLowerCase() === "advance",
          extra_pricing: (storeData.plan || "").toLowerCase() === "advance",
        },
        // 🔥 NAYA: Trial aur Limit data backend se set karo
        daysLeftInTrial: storeData.days_left_in_trial || 0,
        productCount: storeData.product_count || 0,
        productLimit: storeData.product_limit || 1000,
      });

    } catch (err) {
      console.error("Plan fetch failed:", err);
    } finally {
      if (showLoader) setLoading(false);
    }
  }, [resolveShop, shopOverride]);

  useEffect(() => {
    refresh(true, shopOverride);
  }, [refresh, shopOverride]);

  return {
    ...data,
    loading,
    isAdvance: data.plan === "advance" && data.status === "active",
    isBasic: data.plan === "basic" || !data.plan,
    isExpired: data.status === "expired", // 🔥 NAYA
    refresh,
  };
}