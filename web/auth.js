/* Remote-access helper for Catbot's web pages.
 *
 * 1. AUTH: if the server has CATBOT_AUTH_TOKEN set and we're not on this
 *    PC, every /api call needs the token. This patches window.fetch to
 *    attach it from localStorage; on the first 401 it asks once, saves,
 *    and retries — so from catbot.annavillarreal.com Anna types her
 *    passphrase one time per browser.
 * 2. SENTRY (optional): if SENTRY_BROWSER_DSN is configured, loads the
 *    browser SDK so JS errors from the web UI (local or on the Jetson
 *    domain) land in Sentry next to the server's events.
 */
(function () {
  const KEY = 'catbot_token';
  const realFetch = window.fetch.bind(window);

  function withToken(input, init) {
    const token = localStorage.getItem(KEY);
    if (!token) return [input, init];
    init = init || {};
    const headers = new Headers(init.headers || {});
    if (!headers.has('Authorization')) headers.set('Authorization', 'Bearer ' + token);
    init.headers = headers;
    return [input, init];
  }

  let googleMode = false;   // set from /api/client-config below

  window.fetch = async function (input, init) {
    const url = typeof input === 'string' ? input : input.url;
    const isApi = url && (url.startsWith('/api') ||
      (url.startsWith(location.origin) && new URL(url).pathname.startsWith('/api')));
    if (!isApi) return realFetch(input, init);

    let [i2, n2] = withToken(input, init);
    let res = await realFetch(i2, n2);
    if (res.status === 401 && googleMode) {
      // Google-login mode: a 401 means the session expired — sign in again
      location.href = '/auth/login';
      return res;
    }
    if (res.status === 401) {
      const entered = prompt('🔒 Catbot passphrase? (set as CATBOT_AUTH_TOKEN on the server)');
      if (entered) {
        localStorage.setItem(KEY, entered.trim());
        // cookie fallback lets <img>/EventSource-style requests through too
        document.cookie = KEY + '=' + encodeURIComponent(entered.trim()) +
          ';path=/;max-age=31536000;SameSite=Lax';
        [i2, n2] = withToken(input, init);
        res = await realFetch(i2, n2);
      }
    }
    return res;
  };

  // auth mode + optional browser-side Sentry
  realFetch('/api/client-config').then(r => r.json()).then(cfg => {
    googleMode = !!cfg.google_auth;
    if (!cfg.sentry_browser_dsn) return;
    const s = document.createElement('script');
    s.src = 'https://browser.sentry-cdn.com/9.42.0/bundle.tracing.min.js';
    s.crossOrigin = 'anonymous';
    s.onload = function () {
      if (window.Sentry) window.Sentry.init({
        dsn: cfg.sentry_browser_dsn,
        tracesSampleRate: 0.1,
        environment: location.hostname === 'localhost' ? 'local' : 'remote',
      });
    };
    document.head.appendChild(s);
  }).catch(() => {});
})();
