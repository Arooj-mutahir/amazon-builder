// src/hooks/usePlan.js
import { useEffect, useState, useCallback } from "react";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL || `${window.location.origin}/api/shopify`;

const FALLBACK = {
  plan: "basic",
  status: "active",
  features: {
    manual_sync: false, 
    auto_sync: false, 
    extra_pricing: false,
  },
  daysLeftInTrial: 0,
  productCount: 0,
  productLimit: 1000,
};

export function usePlan(shopDomain) {
  const [data, setData] = useState(FALLBACK);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async (showLoader = false) => {
    if (showLoader) setLoading(true);

    // 🔥 AGAR SHOP DOMAIN NAHI HAI TOH KUCH MAT KARO (WAIT KARO)
    if (!shopDomain) {
      setLoading(false);
      return;
    }

    try {
      const res = await axios.get(`${API_URL}/stores/by-shop?shop=${shopDomain}`);
      const storeData = res.data || {};
      
      setData({
        plan: (storeData.plan || "basic").toLowerCase(), 
        status: (storeData.plan_status || "active").toLowerCase(), 
        features: {
          manual_sync: (storeData.plan || "").toLowerCase() === "advance",
          auto_sync: (storeData.plan || "").toLowerCase() === "advance",
          extra_pricing: (storeData.plan || "").toLowerCase() === "advance",
        },
        daysLeftInTrial: storeData.days_left_in_trial || 0,
        productCount: storeData.product_count || 0,
        productLimit: storeData.product_limit || 1000,
      });
    } catch (err) {
      console.error("Plan fetch failed:", err);
    } finally {
      if (showLoader) setLoading(false);
    }
  }, [shopDomain]);

  // 🔥 SHOP DOMAIN CHANGE HONE PAR REFRESH
  useEffect(() => {
    if (shopDomain) {
      refresh(true);
    } else {
      setLoading(false);  // 🔥 IMPORTANT: Agar shopDomain nahi hai toh loading false karo
    }
  }, [shopDomain, refresh]);

  return {
    ...data,
    loading,
    isAdvance: data.plan === "advance" && data.status === "active",
    isBasic: data.plan === "basic" || !data.plan,
    isExpired: data.status === "expired",
    refresh,
  };
}