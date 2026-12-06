// src/App.jsx
import { useState, useEffect, useCallback, useRef, Component } from 'react';
import axios from 'axios';
import { AlertTriangle, Sparkles, Loader2, Clock, ShieldAlert, RefreshCw } from 'lucide-react';

import DashboardView from './components/DashboardView';
import Settings from './components/Settings';
import ManualSync from './components/ManualSync';
import ImportModal from './components/ImportModal';
import Billing from './components/Billing';
import { usePlan } from './hooks/usePlan';

const BACKEND_URL = "https://amazon-builder-production.up.railway.app";
const API_URL = `${BACKEND_URL}/api/shopify`;
const SHOP_STORAGE_KEY = 'shopify_shop_domain';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// URL params, App Bridge config, aur base64 `host` param se shop domain extract karo
function extractShopFromContext() {
  const urlParams = new URLSearchParams(window.location.search);

  const shopParam = urlParams.get('shop');
  if (shopParam && shopParam.trim()) {
    return shopParam.trim();
  }

  if (window.shopify?.config?.shop) {
    return String(window.shopify.config.shop).trim();
  }

  const hostParam = urlParams.get('host');
  if (hostParam) {
    try {
      const normalized = hostParam.replace(/-/g, '+').replace(/_/g, '/');
      const decoded = atob(normalized);
      const myshopifyMatch = decoded.match(/([a-zA-Z0-9-]+\.myshopify\.com)/);
      if (myshopifyMatch) return myshopifyMatch[1];

      const adminMatch = decoded.match(/admin\.shopify\.com\/store\/([a-zA-Z0-9-]+)/);
      if (adminMatch) return `${adminMatch[1]}.myshopify.com`;
    } catch {
      // Malformed host parameter ignore karein
    }
  }

  return '';
}

// App Bridge JWT (idToken) ke `dest` claim se shop domain extract karo (fallback)
function extractShopFromIdToken(token) {
  if (!token || typeof token !== 'string') return '';
  try {
    const parts = token.split('.');
    if (parts.length < 2) return '';
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const payload = JSON.parse(atob(base64));
    if (payload?.dest) {
      return String(payload.dest).replace(/^https?:\/\//, '').replace(/\/.*$/, '').trim();
    }
  } catch {
    // Token decode failure ignore karein
  }
  return '';
}

class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }
  static getDerivedStateFromError() {
    return { hasError: true };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="p-8 flex flex-col items-center justify-center text-center h-full">
          <AlertTriangle size={48} className="text-red-500 mb-4" />
          <h2 className="text-xl font-bold text-gray-900 mb-2">Kuch Gadbad Ho Gayi!</h2>
          <p className="text-gray-500 mb-4">Page load karte waqt error aa gaya. Kripya page refresh karein.</p>
          <button onClick={() => window.location.reload()} className="bg-gray-900 text-white px-4 py-2 rounded-lg">
            Refresh Page
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function App() {
  const [activeTab, setActiveTab] = useState('dashboard');
  const [isAutoSyncEnabled, setIsAutoSyncEnabled] = useState(null);

  const [url, setUrl] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalKey, setModalKey] = useState(0);

  const [stores, setStores] = useState([]);
  const [selectedStore, setSelectedStore] = useState('');
  const [selectedStoreId, setSelectedStoreId] = useState(null);

  // Global app initialization loading & error state
  const [appLoading, setAppLoading] = useState(true);
  const [appError, setAppError] = useState('');
  const initRunIdRef = useRef(0);

  const {
    isAdvance, isBasic, isExpired,
    daysLeftInTrial, productCount, productLimit,
    loading: planLoading,
  } = usePlan(selectedStore);

  const [markup, setMarkup] = useState(() => localStorage.getItem('global_markup') || '0');
  const [markupType, setMarkupType] = useState(() => localStorage.getItem('global_markup_type') || 'percent');
  const [extraPercent, setExtraPercent] = useState(() => localStorage.getItem('global_extra_percent') || '0');
  const [taxRate, setTaxRate] = useState(() => localStorage.getItem('global_tax_rate') || '0');
  const [comparePriceMarkup, setComparePriceMarkup] = useState(() => localStorage.getItem('global_compare_markup') || '0');

  const [collections, setCollections] = useState([]);
  const [selectedCollections, setSelectedCollections] = useState([]);

  // Tab switch karte waqt URL ke query params (?shop=...) ko preserve karein
  const buildUrlWithSearch = useCallback((pathname, shopFallback = '') => {
    if (window.location.search) {
      return `${pathname}${window.location.search}`;
    }
    const savedShop = shopFallback || selectedStore || localStorage.getItem(SHOP_STORAGE_KEY) || '';
    return savedShop ? `${pathname}?shop=${encodeURIComponent(savedShop)}` : pathname;
  }, [selectedStore]);

  // 🔥 INIT APP: Wait/poll for Shop Domain & App Bridge + Fallbacks (localStorage -> DB first store)
  const initApp = useCallback(async () => {
    const currentRunId = ++initRunIdRef.current;
    const isStale = () => currentRunId !== initRunIdRef.current;

    setAppLoading(true);
    setAppError('');

    try {
      // 1. Poll/wait up to ~3 seconds (12 * 250ms) taake URL param ya App Bridge initialize ho sake
      let resolvedShop = extractShopFromContext();
      const maxAttempts = 12;

      for (let attempt = 0; attempt < maxAttempts; attempt++) {
        if (isStale()) return;

        resolvedShop = extractShopFromContext();
        const isBridgeReady = Boolean(window.shopify && typeof window.shopify.idToken === 'function');

        if (resolvedShop && isBridgeReady) break;
        // Agar shop URL/context se mil gaya ho aur App Bridge script na ho (jaise local dev), zyada wait na karein
        if (resolvedShop && attempt >= 3) break;

        await sleep(250);
      }

      if (isStale()) return;

      // 2. App Bridge se session token (idToken) lein
      let sessionToken = null;
      if (window.shopify && typeof window.shopify.idToken === 'function') {
        try {
          sessionToken = await window.shopify.idToken();
        } catch (e) {
          console.warn("ID Token error:", e?.message || e);
        }
      }

      if (isStale()) return;

      // 3. Agar abhi bhi shop na mila ho, toh token ke `dest` claim ya localStorage fallback use karein
      if (!resolvedShop && sessionToken) {
        resolvedShop = extractShopFromIdToken(sessionToken);
      }
      if (!resolvedShop) {
        resolvedShop = localStorage.getItem(SHOP_STORAGE_KEY) || '';
        if (resolvedShop) {
          console.log("ℹ️ Using shop domain from localStorage fallback:", resolvedShop);
        }
      }

      // 4. Token exchange (agar shop aur sessionToken dono mojood hain)
      if (resolvedShop && sessionToken) {
        try {
          console.log("🔄 Sending token to backend for:", resolvedShop);
          await axios.post(`${API_URL}/token-exchange`, {
            shop: resolvedShop,
            id_token: sessionToken
          });
          console.log("✅ Store saved to database via token exchange.");
        } catch (tokenErr) {
          console.warn("⚠️ Token exchange failed, continuing with store lookup:", tokenErr?.message || tokenErr);
        }
      }

      if (isStale()) return;

      // 5. Database se stores fetch karein
      const res = await axios.get(`${API_URL}/stores`);
      if (isStale()) return;

      const storeList = Array.isArray(res.data) ? res.data : [];
      setStores(storeList);

      let foundStore = null;
      if (storeList.length > 0) {
        if (resolvedShop) {
          foundStore = storeList.find(s => s.shop_domain === resolvedShop);
        }
        // Fallback: agar URL/localStorage wala store list mein na ho ya khali ho, toh DB ka pehla store use karein
        if (!foundStore) {
          foundStore = storeList[0];
          console.log("ℹ️ Falling back to first store from database:", foundStore.shop_domain);
        }
      }

      if (foundStore) {
        setSelectedStore(foundStore.shop_domain);
        setSelectedStoreId(foundStore.id);
        localStorage.setItem(SHOP_STORAGE_KEY, foundStore.shop_domain);
        setAppError('');
      } else if (resolvedShop) {
        // Agar /stores khali tha lekin shop domain pata hai toh /stores/by-shop se auto-create/fetch karein
        const byShopRes = await axios.get(`${API_URL}/stores/by-shop?shop=${encodeURIComponent(resolvedShop)}`);
        if (isStale()) return;

        if (byShopRes.data?.shop_domain) {
          const createdStore = { id: byShopRes.data.id, shop_domain: byShopRes.data.shop_domain };
          setStores([createdStore]);
          setSelectedStore(createdStore.shop_domain);
          setSelectedStoreId(createdStore.id);
          localStorage.setItem(SHOP_STORAGE_KEY, createdStore.shop_domain);
          setAppError('');
        } else {
          setAppError("Shop domain not found. Please open the app from Shopify Admin.");
        }
      } else {
        setAppError("Shop domain not found. Please open the app from Shopify Admin.");
      }
    } catch (err) {
      if (!isStale()) {
        console.error("❌ App initialization / fetch stores fail:", err);
        setAppError(err.response?.data?.detail || "Failed to connect to your Shopify store. Please try again.");
      }
    } finally {
      if (!isStale()) {
        setAppLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    initApp();
    return () => {
      initRunIdRef.current += 1;
    };
  }, [initApp]);

  // ✅ URL-based initial tab detection
  useEffect(() => {
    if (appLoading || planLoading) return;
    if (isAdvance === undefined || isAdvance === null) return;

    const path = window.location.pathname;
    if (path.includes('settings')) setActiveTab('settings');
    else if (path.includes('manual-sync')) {
      if (!isAdvance) {
        setActiveTab('billing');
        window.history.replaceState({}, '', buildUrlWithSearch('/billing'));
      } else {
        setActiveTab('manual-sync');
      }
    }
    else if (path.includes('billing')) setActiveTab('billing');
    else setActiveTab('dashboard');
  }, [isAdvance, appLoading, planLoading, buildUrlWithSearch]);

  // Keep selectedStoreId in sync
  useEffect(() => {
    if (!selectedStore || stores.length === 0) return;
    const store = stores.find(s => s.shop_domain === selectedStore);
    if (store && store.id !== selectedStoreId) {
      setSelectedStoreId(store.id);
    }
  }, [selectedStore, stores, selectedStoreId]);

  // Fetch collections
  useEffect(() => {
    let cancelled = false;
    const fetchCollections = async () => {
      setSelectedCollections([]);
      setCollections([]);
      if (!selectedStore) return;

      try {
        const res = await axios.get(`${API_URL}/collections?shop=${encodeURIComponent(selectedStore)}`);
        if (!cancelled && res.data.collections) {
          setCollections(res.data.collections);
        }
      } catch (err) {
        console.error("Failed to fetch collections", err);
      }
    };
    fetchCollections();
    return () => { cancelled = true; };
  }, [selectedStore]);

  // ✅ Auto-sync status sirf Advance user ke liye fetch karo
  useEffect(() => {
    const fetchAutoSyncStatus = async () => {
      if (!selectedStoreId) return;
      if (!isAdvance) {
        setIsAutoSyncEnabled(false);
        return;
      }
      try {
        const res = await axios.get(`${API_URL}/auto-sync/status?store_id=${selectedStoreId}`);
        setIsAutoSyncEnabled(res.data.enabled);
      } catch (err) {
        console.error("Failed to fetch auto-sync status", err);
        setIsAutoSyncEnabled(false);
      }
    };
    fetchAutoSyncStatus();
  }, [selectedStoreId, isAdvance]);

  // ✅ handleToggleAutoSync par plan guard
  const handleToggleAutoSync = useCallback(async () => {
    if (!isAdvance) {
      alert("Auto-Sync is an Advance Plan feature. Please upgrade.");
      return;
    }
    if (isAutoSyncEnabled === null) return;
    const newState = !isAutoSyncEnabled;
    setIsAutoSyncEnabled(newState);

    try {
      await axios.post(`${API_URL}/auto-sync/toggle?store_id=${selectedStoreId}`, {
        enabled: newState
      });
    } catch (err) {
      console.error("Failed to update auto-sync", err);
      setIsAutoSyncEnabled(!newState);
      alert("Failed to update Auto-Sync setting.");
    }
  }, [isAdvance, isAutoSyncEnabled, selectedStoreId]);

  const handleModalImport = useCallback(async (importUrl) => {
    if (!importUrl) { setError("Please enter a valid URL"); return; }
    if (!selectedStore) { setError("Please connect a Shopify store first"); return; }

    setLoading(true);
    setError('');
    setSuccessMsg('');

    try {
      const payloadExtra = isAdvance ? parseFloat(extraPercent || 0) : 0;
      const payloadTax = isAdvance ? parseFloat(taxRate || 0) : 0;
      const payloadCompare = isAdvance ? parseFloat(comparePriceMarkup || 0) : 0;

      const res = await axios.post(`${API_URL}/app/add-product`, {
        amazon_url: importUrl,
        shop_domain: selectedStore,
        markup: parseFloat(markup || 0),
        markup_type: markupType,
        extra_percent: payloadExtra,
        tax_rate: payloadTax,
        compare_price_markup: payloadCompare,
        collection_ids: selectedCollections,
        auto_sync: isAdvance ? isAutoSyncEnabled : false
      });

      setSuccessMsg(`✅ ${res.data.message}. Check backend terminal.`);
      setUrl('');
      setModalKey(prev => prev + 1);
      setIsModalOpen(false);
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to connect to backend.';
      setError(msg);
      alert(msg);
    } finally {
      setLoading(false);
    }
  }, [selectedStore, markup, markupType, extraPercent, taxRate, comparePriceMarkup, selectedCollections, isAutoSyncEnabled, isAdvance]);

  const handleBackFromSettings = useCallback(() => {
    setMarkup(localStorage.getItem('global_markup') || '0');
    setMarkupType(localStorage.getItem('global_markup_type') || 'percent');
    setExtraPercent(localStorage.getItem('global_extra_percent') || '0');
    setTaxRate(localStorage.getItem('global_tax_rate') || '0');
    setComparePriceMarkup(localStorage.getItem('global_compare_markup') || '0');
    setActiveTab('dashboard');
    window.history.pushState({}, '', buildUrlWithSearch('/'));
  }, [buildUrlWithSearch]);

  const handleTabChange = useCallback((tab) => {
    if (tab === 'manual-sync' && !isAdvance) {
      alert("Manual Sync is an Advance Plan feature. Please upgrade.");
      setActiveTab('billing');
      window.history.replaceState({}, '', buildUrlWithSearch('/billing'));
      return;
    }

    setActiveTab(tab);
    const pathMap = { dashboard: '/', 'manual-sync': '/manual-sync', settings: '/settings', billing: '/billing' };
    window.history.pushState({}, '', buildUrlWithSearch(pathMap[tab] || '/'));
  }, [isAdvance, buildUrlWithSearch]);

  // 1. Loading State Guard: Jab tak appLoading true ho ya store resolve hone ke baad plan load ho raha ho, spinner dikhao
  if (appLoading || (selectedStore && planLoading)) {
    return (
      <div className="h-screen w-full flex flex-col items-center justify-center bg-[#F8F9FA]">
        <Loader2 className="animate-spin text-green-600 mb-4" size={40} />
        <p className="text-gray-500 font-medium">Loading your workspace...</p>
      </div>
    );
  }

  // 2. Error Screen: Sirf tab dikhao jab appLoading false ho AND selectedStore truly na mila ho
  if (!selectedStore && !appLoading) {
    return (
      <div className="h-screen w-full flex flex-col items-center justify-center bg-[#F8F9FA] p-6 text-center">
        <AlertTriangle size={48} className="text-red-500 mb-4" />
        <h2 className="text-xl font-bold text-gray-900 mb-2">Store Connection Error</h2>
        <p className="text-gray-600 mb-6 max-w-md">
          {appError || "Shop domain not found. Please open the app from Shopify Admin or retry."}
        </p>
        <div className="flex items-center gap-3">
          <button
            onClick={initApp}
            className="bg-gray-900 hover:bg-gray-800 text-white px-5 py-2.5 rounded-lg font-medium flex items-center gap-2 transition"
          >
            <RefreshCw size={16} /> Retry
          </button>
          <button
            onClick={() => window.location.reload()}
            className="border border-gray-300 bg-white hover:bg-gray-50 text-gray-700 px-5 py-2.5 rounded-lg font-medium transition"
          >
            Refresh Page
          </button>
        </div>
      </div>
    );
  }

  // 🔥 NAYA: Warning Banner Component (Trial aur Limit ke liye)
  const renderBanner = () => {
    if (isExpired) {
      return (
        <div className="bg-red-600 text-white text-center py-2.5 text-sm font-medium flex justify-center items-center gap-2">
          <ShieldAlert size={18} /> Your trial has expired. Please subscribe to a plan to continue.
        </div>
      );
    }
    if (daysLeftInTrial > 0 && !isAdvance) {
      return (
        <div className="bg-yellow-100 text-yellow-800 text-center py-2.5 text-sm font-medium flex justify-center items-center gap-2 border-b border-yellow-200">
          <Clock size={18} /> Your Basic Trial expires in <b>{daysLeftInTrial} days</b>. Upgrade to keep features.
        </div>
      );
    }
    if (productCount >= (productLimit * 0.8)) {
      return (
        <div className="bg-orange-100 text-orange-800 text-center py-2.5 text-sm font-medium flex justify-center items-center gap-2 border-b border-orange-200">
          <AlertTriangle size={18} /> You have used {productCount}/{productLimit} product limit. Upgrade for more.
        </div>
      );
    }
    return null;
  };

  return (
    <ErrorBoundary>
      <div className="flex flex-col h-screen bg-[#F8F9FA] font-sans text-gray-800">
        {renderBanner()}

        <main className="flex-1 flex flex-col overflow-y-auto">
          <header className="h-20 bg-white border-b border-gray-200 flex items-center justify-between px-8 shrink-0">
            <div className="flex flex-col">
              <h2 className="text-xl font-bold capitalize">{activeTab.replace('-', ' ')}</h2>
              <p className="text-xs text-gray-500 mt-0.5">
                Overview of your Amazon catalog imports, pricing rules, and real-time sync health.
              </p>
            </div>

            <div className="flex items-center gap-4">
              <span className={`px-3 py-1.5 rounded-full text-xs font-bold ${
                isAdvance ? "bg-purple-100 text-purple-700" : "bg-gray-100 text-gray-600"
              }`}>
                {isAdvance ? "⭐ Advance" : "Basic"}
                {isExpired && " (Expired)"}
              </span>

              {isBasic && !isExpired && (
                <button onClick={() => handleTabChange('billing')} className="bg-gradient-to-r from-purple-600 to-pink-600 text-white text-sm px-4 py-2 rounded-lg font-medium flex items-center gap-1.5 shadow-sm hover:opacity-90 transition">
                  <Sparkles size={16} /> Upgrade
                </button>
              )}

              {isExpired && (
                <button onClick={() => handleTabChange('billing')} className="bg-red-600 text-white text-sm px-4 py-2 rounded-lg font-medium flex items-center gap-1.5 shadow-sm hover:bg-red-700 transition">
                  <ShieldAlert size={16} /> Subscribe Now
                </button>
              )}

              {isAdvance && (
                <button onClick={() => handleTabChange('manual-sync')} className="border border-gray-300 bg-white text-gray-700 px-4 py-2 rounded-lg text-sm font-medium hover:bg-gray-50 transition-colors shadow-sm">
                  View Sync Logs
                </button>
              )}
            </div>
          </header>

          <div className="p-8">
            {activeTab === 'dashboard' && (
              <DashboardView
                url={url} setUrl={setUrl} loading={loading} onSubmit={handleModalImport}
                isAutoSyncEnabled={isAutoSyncEnabled} onToggleAutoSync={handleToggleAutoSync}
                collections={collections} selectedCollections={selectedCollections} setSelectedCollections={setSelectedCollections}
                markup={markup} markupType={markupType}
                extraPercent={isAdvance ? extraPercent : '0'}
                taxRate={isAdvance ? taxRate : '0'}
                comparePriceMarkup={isAdvance ? comparePriceMarkup : '0'}
                API_URL={API_URL} selectedStoreId={selectedStoreId}
                isAdvance={isAdvance}
                isExpired={isExpired}
                productCount={productCount}
                productLimit={productLimit}
              />
            )}

            {activeTab === 'manual-sync' && isAdvance && (
              <ManualSync API_URL={API_URL} selectedStoreId={selectedStoreId} isAutoSyncEnabled={isAutoSyncEnabled} onToggleAutoSync={handleToggleAutoSync} />
            )}

            {activeTab === 'settings' && (
              <Settings onBack={handleBackFromSettings} storeId={selectedStoreId} API_URL={API_URL} shopDomain={selectedStore} />
            )}

            {activeTab === 'billing' && <Billing shopDomain={selectedStore} />}
          </div>
        </main>

        <ImportModal
          key={modalKey} isOpen={isModalOpen} onClose={() => setIsModalOpen(false)} onImport={handleModalImport}
          loading={loading} error={error} markup={markup} markupType={markupType}
          extraPercent={isAdvance ? extraPercent : '0'}
          taxRate={isAdvance ? taxRate : '0'}
          comparePriceMarkup={isAdvance ? comparePriceMarkup : '0'}
          collections={collections} selectedCollections={selectedCollections}
          setSelectedCollections={setSelectedCollections} isAutoSyncEnabled={isAutoSyncEnabled} onToggleAutoSync={handleToggleAutoSync}
        />
      </div>
    </ErrorBoundary>
  );
}
