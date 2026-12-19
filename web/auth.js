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
  // Google-login mode: a "Sign out" button in each page's header bar (so it
  // never covers the chat box or Hunt now), showing who is signed in.
  // /auth/logout clears the session and returns to the Google sign-in.
  function addSignOut() {
    realFetch('/api/me').then(r => r.ok ? r.json() : null).then(me => {
      if (!me || !me.user || document.getElementById('catbot-signout')) return;
      const a = document.createElement('a');
      a.id = 'catbot-signout';
      a.href = '/auth/logout';
      a.textContent = '⏻ Sign out';
      a.title = 'Signed in as ' + (me.user.email || me.user.name || '') + ' — click to sign out';
      a.style.cssText = 'margin-left:auto;padding:5px 12px;border-radius:999px;' +
        'font:12px system-ui,sans-serif;color:#e6dcff;white-space:nowrap;' +
        'background:rgba(20,10,40,.85);border:1px solid #8a5cff;' +
        'text-decoration:none;cursor:pointer;position:relative;z-index:5';
      const place = () => {
        const header = document.querySelector('body > header');
        if (header) {
          // jobs/sweeps already push "Hunt now" right; sit just after it
          if ([...header.children].some(c => getComputedStyle(c).marginLeft === 'auto' ||
                                             c.id === 'hunt')) a.style.marginLeft = '8px';
          header.appendChild(a);
        } else {
          a.style.cssText += ';position:fixed;top:10px;right:10px;margin:0';
          document.body.appendChild(a);
        }
      };
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', place);
      else place();
    }).catch(() => {});
  }

  realFetch('/api/client-config').then(r => r.json()).then(cfg => {
    googleMode = !!cfg.google_auth;
    if (googleMode) addSignOut();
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
