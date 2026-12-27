(function(root) {
  'use strict';
  function localHost(host) {
    host = host.replace(/^\[|\]$/g, '').toLowerCase();
    return host === 'localhost' || host === '::1' || /^127\./.test(host);
  }
  function lanHost(host) {
    const h = host.replace(/^\[|\]$/g, '').toLowerCase();
    return localHost(h) || /^10\.|^192\.168\.|^172\.(1[6-9]|2[0-9]|3[01])\./.test(h) ||
      /^(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):/i.test(h) || (!h.includes(':') && !h.includes('.')) ||
      /\.(local|lan|home\.arpa)$/.test(h);
  }
  function inspectAddress(value, origin, port = 3001) {
    const browser = new URL(origin);
    let issue = '', suggestion = '';
    try {
      const url = new URL(value);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) issue = 'Enter an HTTP or HTTPS server address without credentials.';
      else if (localHost(url.hostname)) issue = 'Localhost only works on the server itself. TVs and other devices need the server’s LAN address.';
      else if (['aiostreams', 'aiometadata', 'portal'].includes(url.hostname) || url.hostname.endsWith('.yourdomain.com')) issue = 'This address is a Docker service name or example. Use your server’s LAN address or public domain.';
    } catch (_) { issue = 'Enter your server’s LAN address or public domain.'; }
    // A public portal domain does not imply that the streaming port has TLS or is exposed.
    if (lanHost(browser.hostname) && !localHost(browser.hostname)) {
      const portStr = String(port).trim();
      const portNum = /^\d+$/.test(portStr) ? Number(portStr) : NaN;
      if (Number.isInteger(portNum) && portNum >= 1 && portNum <= 65535) {
        const detected = new URL(browser.origin);
        detected.protocol = 'http:';
        detected.port = String(portNum);
        suggestion = detected.origin;
      }
    }
    return {issue, suggestion};
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {inspectAddress};
  if (!root.document) return;
  let env = {};
  const input = root.document.getElementById('base-url');
  const help = root.document.getElementById('address-guidance');
  const button = root.document.getElementById('use-detected-address');
  if (!input || !help || !button) return;
  function refresh(next) {
    if (next) env = next;
    const result = inspectAddress(input.value, root.location.origin, env.ports?.aiostreams || env.PORT_AIOSTREAMS || 3001);
    help.textContent = result.issue;
    button.hidden = !result.suggestion || !result.issue || input.value === result.suggestion;
    button.onclick = () => {
      input.value = result.suggestion;
      input.dispatchEvent(new Event('input', {bubbles:true}));
      input.dispatchEvent(new Event('change', {bubbles:true}));
      help.textContent = 'Address selected. Connect your stack to apply it, then reinstall the manifest on your other devices.';
      button.hidden = true;
    };
  }
  input.addEventListener('input', () => refresh());
  root.portalAddress = {refresh};
  refresh();
})(typeof window !== 'undefined' ? window : globalThis);
