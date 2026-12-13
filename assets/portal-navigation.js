/* Move existing controls, never recreate them: unsaved settings and listeners survive navigation. */
(function (root) {
  'use strict';
  function createNavigation(doc, win) {
    const main = doc.querySelector('main');
    if (!main || doc.getElementById('portal-pages')) return null;
    const host = doc.createElement('div');
    host.id = 'portal-pages';
    const pages = {};
    const panels = new Map();
    const taskGroups = new Map();
    const pageLinks = new Map();
    const groupedPages = {
      'services-health': { description: 'Watch the fleet, open a service, or investigate a problem.', labels: ['Services', 'Health', 'Troubleshooting'] },
      tools: { description: 'Maintain your stack, manage updates and protect your configuration.', labels: ['Maintenance', 'Import & export', 'Activity'] },
      people: { description: 'Share your player with separate profiles and watch history.', labels: ['Player users'] }
    };
    // Ops-terminal page headers: every page opens with a `$ ~/path`
    // mono title and a one-line lede (mockups 8/9 blend).
    const pagePaths = {
      home: '~/home', streaming: '~/streaming', 'catalog-playback': '~/catalog',
      extras: '~/extras', 'remote-access': '~/remote',
      'services-health': '~/services --health', people: '~/people', tools: '~/tools'
    };
    const pageLedes = {
      home: 'Your stack at a glance: what is running, what needs attention, and the one link your players need.',
      streaming: 'Accounts and providers that find your streams: debrid, Usenet, and the optional extras.',
      'catalog-playback': 'What appears in your players: catalogs, artwork, anime metadata, subtitles, and playback preferences.',
      extras: 'Anime sources and live TV — the optional catalogs that round out your players.',
      'remote-access': 'Reach your stack from outside your network through a Cloudflare Tunnel.'
    };
    // Eight pages; no dedicated Setup page and no Quick-settings hub: each
    // section lives where it belongs and Home carries status plus connect.
    const definitions = [
      ['home', 'Home', ['startup-readiness', 'home-guide', 'ready-actions', 'manifest', 'quick-settings-group', 'playback-test-card']],
      ['streaming', 'Streaming', ['step-streaming-providers']],
      ['catalog-playback', 'Catalog & playback', ['step-addon-catalogs']],
      ['extras', 'Extras', ['anime-section-card', 'live-tv-section']],
      ['remote-access', 'Remote access', ['step-admin-network']],
      ['services-health', 'Services & Health', ['integrations', 'telemetry', 'operations']],
      ['people', 'People', ['player-users']],
      ['tools', 'Tools', ['maintenance', 'configuration-tools', 'activity-journal']]
    ];
    main.insertBefore(host, doc.querySelector('.workspace-grid'));
    // Setup output stays available on every page, even while Home is hidden.
    const progress = doc.getElementById('progress-panel');
    if (progress) main.insertBefore(progress, host);
    // Sections that leave #setup-form keep their inputs serialized with it.
    const setupForm = doc.getElementById('setup-form');
    function stampFormMembership(root) {
      if (!setupForm) return;
      for (const selector of ['input', 'select', 'textarea']) {
        for (const element of root.querySelectorAll(selector)) {
          if (!element.getAttribute('form')) element.setAttribute('form', 'setup-form');
        }
      }
    }
    for (const [name, title, ids] of definitions) {
      const page = doc.createElement('section');
      page.className = 'portal-page';
      page.dataset.portalPage = name;
      page.setAttribute('aria-label', title);
      pages[name] = page;
      host.appendChild(page);
      const grouped = groupedPages[name];
      const heading = doc.createElement('header');
      heading.className = 'portal-page-header';
      const titleNode = doc.createElement('h1');
      titleNode.textContent = pagePaths[name] || '~/' + name;
      const description = doc.createElement('p');
      description.textContent = grouped ? grouped.description : (pageLedes[name] || '');
      heading.append(titleNode, description);
      page.appendChild(heading);
      let subnav;
      if (grouped) {
        subnav = doc.createElement('nav');
        subnav.className = 'portal-page-subnav';
        subnav.setAttribute('aria-label', title + ' sections');
        page.appendChild(subnav);
        panels.set(page, []);
        pageLinks.set(page, []);
      }
      for (const [index, id] of ids.entries()) {
        const node = doc.getElementById(id);
        if (!node) continue;
        const group = node.parentElement?.matches('details.tool-group') ? node.parentElement : node;
        // Only sections that came out of #setup-form keep form membership;
        // panels like the Home status card never belonged to it.
        const belongsToForm = setupForm ? setupForm.contains(node) : false;
        page.appendChild(group);
        if (belongsToForm) stampFormMembership(group);
        if (grouped) {
          group.classList.add('portal-page-group');
          group.dataset.pagePanel = id;
          // Do NOT force a DETAILS group open here: player-users.js loads
          // its data when the panel opens, so opening at build would fetch
          // on every portal load. showTarget opens it on navigation instead.
          panels.get(page).push(group);
          const link = doc.createElement('a');
          link.href = '#' + id;
          link.textContent = grouped.labels[index];
          subnav.appendChild(link);
          pageLinks.get(page).push(link);
        }
      }
    }
    const quickSettingLocations = [
      {id: 'streaming-mode', selector: '.streaming-mode-section', target: 'quick-setting-streaming', title: 'Choose streaming mode in Home quick settings'},
      {id: 'aiometadata-template', selector: '.template-selector-box', target: 'quick-setting-metadata-preset', title: 'Choose and apply a catalog preset in Home quick settings'},
      {id: 'enable-dmm', target: 'quick-control-dmm', title: 'Manage Zilean in Home quick settings'},
      {id: 'zilean-pause-scraping', target: 'quick-control-zilean-pause', title: 'Manage Zilean background imports in Home quick settings'},
      {id: 'jellyfin-enabled', target: 'quick-control-jellyfin', title: 'Manage the Web Player bridge in Home quick settings'},
      {id: 'aio-precache-next-episode', target: 'quick-control-precache', title: 'Manage episode pre-cache in Home quick settings'}
    ];
    for (const setting of quickSettingLocations) {
      const control = doc.getElementById(setting.id);
      const source = setting.selector ? control?.closest(setting.selector) : control?.closest('label');
      const target = doc.getElementById(setting.target);
      if (!source || !target || !source.parentElement) continue;
      const shortcut = doc.createElement('a');
      shortcut.className = 'quick-setting-location';
      shortcut.href = '#quick-settings';
      shortcut.textContent = setting.title + ' ↗';
      source.replaceWith(shortcut);
      source.classList.add('quick-setting-source-control');
      if (control?.tagName === 'INPUT' || control?.tagName === 'SELECT') {
        control.setAttribute('form', 'setup-form');
      }
      target.appendChild(source);
    }
    // Task navigation moves whole cards so all controls, values and listeners survive.
    const tasks = {
      operations: [
        ['system', 'Full check', ['run-diagnostics', 'recommend-profile']],
        ['network', 'Network', ['btn-test-reachability']],
        ['playback', 'Playback & providers', ['run-smoke-test', 'validate-provider']],
        ['scrapers', 'Scrapers & speed', ['btn-probe-flaresolverr', 'btn-run-benchmark']]
      ],
      maintenance: [
        ['readiness', 'Readiness', ['readiness-output']],
        ['backups', 'Backups', ['btn-refresh-backups', 'btn-export-encrypted-bundle']],
        ['updates', 'Updates', ['show-update-plan']],
        ['storage', 'Storage', ['refresh-resources', 'clean-cache']],
        ['player', 'Player', ['btn-save-player-prefs']]
      ]
    };
    for (const [id, taskDefinitions] of Object.entries(tasks)) {
      const section = doc.getElementById(id);
      const grid = section?.querySelector('.operations-grid');
      if (!section || !grid) continue;
      const nav = doc.createElement('nav');
      nav.className = 'portal-task-nav';
      nav.setAttribute('aria-label', id === 'operations' ? 'Diagnostic tasks' : 'Maintenance tasks');
      section.insertBefore(nav, grid);
      const groups = [];
      for (const [key, title, controls] of taskDefinitions) {
        const cards = controls.map(control => doc.getElementById(control)?.closest('.op-card')).filter(Boolean);
        if (!cards.length) continue;
        const panel = doc.createElement('div');
        panel.className = 'portal-task-panel';
        panel.id = 'portal-task-' + key;
        panel.dataset.portalTask = key;
        panel.setAttribute('aria-label', title);
        for (const card of cards) panel.appendChild(card);
        grid.appendChild(panel);
        const link = doc.createElement('a');
        link.href = '#' + panel.id;
        link.textContent = title;
        nav.appendChild(link);
        groups.push({panel, link});
      }
      taskGroups.set(section, groups);
    }
    // Intra-section tabs (mockup 9): split the big setup cards into
    // one-topic panels reusing the task-panel show/hide machinery.
    // Blocks are MOVED (never recreated) so values and listeners
    // survive; only direct children are picked, stub-DOM safe.
    const directSectionChild = (section, spec) => {
      const kids = Array.from(section.children || []);
      if (spec.startsWith('#')) return kids.find((kid) => kid.id === spec.slice(1)) || null;
      if (spec.startsWith('details.')) {
        const cls = spec.slice('details.'.length);
        return kids.find((kid) => kid.tagName === 'DETAILS' && kid.classList && kid.classList.contains(cls)) || null;
      }
      if (spec.startsWith('.')) {
        const cls = spec.slice(1);
        return kids.find((kid) => kid.classList && kid.classList.contains(cls)) || null;
      }
      return null;
    };
    const sectionTabs = [
      ['step-streaming-providers', [
        ['debrid', 'Debrid', ['#debrid-provider-container']],
        ['usenet', 'Usenet', ['#usenet-primary-container']],
        ['easynews', 'EasyNews', ['#easynews-provider-container']]
      ]],
      ['step-addon-catalogs', [
        ['catalogs', 'Catalogs & extras', ['#metadata-fields']],
        ['optional', 'Optional customizations', ['details.more-options']]
      ]],
      ['step-admin-network', [
        ['access', 'Addresses & password', ['.step-settings-grid', '.endpoints-grid', '#aio-anime-replicas']],
        ['cloudflare', 'Cloudflare tunnel', ['#remote-access-guide']]
      ]]
    ];
    for (const [sectionId, tabDefinitions] of sectionTabs) {
      const section = doc.getElementById(sectionId);
      if (!section) continue;
      const groups = [];
      for (const [key, title, specs] of tabDefinitions) {
        const blocks = specs.map((spec) => directSectionChild(section, spec)).filter(Boolean);
        if (!blocks.length) continue;
        const panel = doc.createElement('div');
        panel.className = 'portal-task-panel';
        panel.id = 'portal-task-' + key;
        panel.dataset.portalTask = key;
        panel.setAttribute('aria-label', title);
        for (const block of blocks) {
          panel.appendChild(block);
          if (block.tagName === 'DETAILS') block.open = true;
        }
        groups.push({ panel, link: null });
      }
      if (!groups.length) continue;
      const nav = doc.createElement('nav');
      nav.className = 'portal-task-nav';
      nav.setAttribute('aria-label', sectionId + ' sections');
      for (const group of groups) {
        const link = doc.createElement('a');
        link.href = '#' + group.panel.id;
        link.textContent = group.panel.getAttribute('aria-label');
        nav.appendChild(link);
        group.link = link;
      }
      const stepNav = Array.from(section.children || []).find((kid) => kid.classList && kid.classList.contains('setup-step-nav')) || null;
      const header = Array.from(section.children || []).find((kid) => kid.classList && kid.classList.contains('setup-step-header'));
      section.insertBefore(nav, header ? (header.nextSibling || section.firstChild) : section.firstChild);
      for (const group of groups) section.insertBefore(group.panel, stepNav);
      taskGroups.set(section, groups);
    }
    // These shells are now empty. Dialogs, setup progress and the parked
    // #setup form shell (its footer submits the same coordinator) stay
    // outside all pages; the CSS hides the emptied shells.
    doc.querySelector('.workspace-grid')?.classList.add('portal-empty-shell');
    doc.getElementById('advanced-tools')?.classList.add('portal-empty-shell');
    const readiness = doc.getElementById('startup-readiness');
    const statusSummary = doc.createElement('aside');
    statusSummary.id = 'portal-status-summary';
    statusSummary.className = 'portal-status-summary';
    statusSummary.setAttribute('aria-label', 'Stack status');
    const statusText = doc.createElement('div');
    statusText.setAttribute('role', 'status');
    const statusTitle = doc.createElement('strong');
    statusTitle.className = 'portal-status-title';
    const statusMessage = doc.createElement('span');
    statusMessage.className = 'portal-status-message';
    statusText.append(statusTitle, statusMessage);
    const statusLink = doc.createElement('a');
    statusLink.href = '#startup-readiness';
    statusLink.textContent = 'View status';
    statusSummary.append(statusText, statusLink);
    main.insertBefore(statusSummary, progress || host);
    function syncStatus() {
      statusTitle.textContent = doc.getElementById('startup-title')?.textContent || 'Stack status';
      statusMessage.textContent = doc.getElementById('startup-message')?.textContent || '';
      statusSummary.dataset.state = readiness?.classList.contains('ready') ? 'ready' : 'attention';
    }
    syncStatus();
    if (win.MutationObserver && readiness) {
      new win.MutationObserver(syncStatus).observe(readiness, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class']});
    }
    const links = Array.from(doc.querySelectorAll('.topbar-nav-link'));
    function targetFor(value) {
      if (typeof value !== 'string') return value;
      let id = value.replace(/^#/, '');
      try { id = decodeURIComponent(id); } catch (_) { return null; }
      // Legacy aliases: old bookmarks land on the page that owns the content.
      if (id === 'health') id = 'telemetry';
      if (id === 'setup') id = 'step-admin-network';
      return doc.getElementById(id);
    }
    function showTarget(value, focus = false) {
      const target = targetFor(value);
      const page = target?.closest('[data-portal-page]');
      // Global status/dialog targets must not unexpectedly hide the current page.
      if (!page && value && value !== '#') return false;
      const active = page || pages.home;
      for (const section of Object.values(pages)) section.hidden = section !== active;
      statusSummary.hidden = active === pages.home;
      const sessionChip = doc.getElementById('topbar-session');
      if (sessionChip) sessionChip.textContent = 'session: ' + active.dataset.portalPage;
      if (panels.has(active)) {
        const groups = panels.get(active);
        const selected = target?.closest('[data-page-panel]') || groups[0];
        for (const group of groups) group.hidden = group !== selected;
        for (const link of pageLinks.get(active)) {
          if (link.getAttribute('href') === '#' + selected?.dataset.pagePanel) link.setAttribute('aria-current', 'page');
          else link.removeAttribute('aria-current');
        }
      }
      for (const link of links) {
        const linked = targetFor(link.getAttribute('href'))?.closest('[data-portal-page]');
        if (linked === active) link.setAttribute('aria-current', 'page');
        else link.removeAttribute('aria-current');
      }
      for (const [section, groups] of taskGroups) {
        if (!active.contains(section) || section.closest('[data-page-panel]')?.hidden) continue;
        const selected = target?.closest('[data-portal-task]') || groups[0]?.panel;
        for (const {panel, link} of groups) {
          panel.hidden = panel !== selected;
          if (panel === selected) link.setAttribute('aria-current', 'page');
          else link.removeAttribute('aria-current');
        }
        // Legacy mode/scope toggles hide these blocks independently of
        // the tab panels; unhide the selected panel's block so a tab
        // never renders blank (mode itself is left untouched).
        const legacyShow = (id) => {
          const el = doc.getElementById(id);
          if (el?.style) el.style.display = 'block';
          if (el && 'hidden' in el) el.hidden = false;
        };
        if (section.id === 'step-streaming-providers') {
          if (selected?.dataset?.portalTask === 'debrid') legacyShow('debrid-provider-container');
          if (selected?.dataset?.portalTask === 'usenet') legacyShow('usenet-primary-container');
        } else if (section.id === 'step-admin-network' && selected?.dataset?.portalTask === 'cloudflare') {
          legacyShow('remote-access-guide');
        }
      }
      let ancestor = target;
      while (ancestor && ancestor !== active) {
        if (ancestor.tagName === 'DETAILS') ancestor.open = true;
        ancestor = ancestor.parentElement;
      }
      if (focus && target) {
        // Focus headings/sections without adding them to the normal Tab sequence.
        if (!target.matches('input,select,textarea,button,a,summary')) target.setAttribute('tabindex', '-1');
        target.focus({ preventScroll: true });
      }
      doc.dispatchEvent(new win.Event("portal:navigation"));
      return true;
    }
    doc.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0) return;
      const link = event.target.closest?.('a[href^="#"]');
      if (link && link.getAttribute('href') !== '#') showTarget(link.getAttribute('href'), true);
    }, true);
    win.addEventListener('hashchange', () => showTarget(win.location.hash, true));
    doc.documentElement.classList.add('portal-navigation-enabled');
    showTarget('');
    showTarget(win.location.hash);
    return { showTarget };
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = { createNavigation };
  if (root.document) root.portalNavigation = createNavigation(root.document, root);
})(typeof window !== 'undefined' ? window : globalThis);
