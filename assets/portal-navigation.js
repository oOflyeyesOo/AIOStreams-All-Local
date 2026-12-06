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
      diagnostics: { description: 'Check service health or investigate a playback and connection problem.', labels: ['Health', 'Troubleshooting'] },
      tools: { description: 'Maintain your stack, manage updates and protect your configuration.', labels: ['Maintenance', 'Import & export'] },
      users: { description: 'Share your player with separate profiles and watch history.', labels: ['Player users'] }
    };
    const definitions = [
      ['overview', 'Overview', ['startup-readiness', 'ready-actions', 'manifest', 'quick-settings', 'playback-test-card']],
      ['setup', 'Setup', ['setup']],
      ['users', 'Users', ['player-users']],
      ['services', 'Services', ['integrations']],
      ['diagnostics', 'Diagnostics', ['telemetry', 'operations']],
      ['tools', 'Tools', ['maintenance', 'configuration-tools']]
    ];
    main.insertBefore(host, doc.querySelector('.workspace-grid'));
    // Setup output stays available on every page, even while Overview is hidden.
    const progress = doc.getElementById('progress-panel');
    if (progress) main.insertBefore(progress, host);
    for (const [name, title, ids] of definitions) {
      const page = doc.createElement('section');
      page.className = 'portal-page';
      page.dataset.portalPage = name;
      page.setAttribute('aria-label', title);
      pages[name] = page;
      host.appendChild(page);
      const grouped = groupedPages[name];
      let subnav;
      if (grouped) {
        const heading = doc.createElement('header');
        heading.className = 'portal-page-header';
        const titleNode = doc.createElement('h1');
        titleNode.textContent = title;
        const description = doc.createElement('p');
        description.textContent = grouped.description;
        heading.append(titleNode, description);
        subnav = doc.createElement('nav');
        subnav.className = 'portal-page-subnav';
        subnav.setAttribute('aria-label', title + ' sections');
        page.append(heading, subnav);
        panels.set(page, []);
        pageLinks.set(page, []);
      }
      for (const [index, id] of ids.entries()) {
        const node = doc.getElementById(id);
        if (!node) continue;
        const group = node.parentElement?.matches('details.tool-group') ? node.parentElement : node;
        page.appendChild(group);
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
      {id: 'streaming-mode', selector: '.streaming-mode-section', target: 'quick-setting-streaming', title: 'Choose streaming mode in Overview quick settings'},
      {id: 'aiometadata-template', selector: '.template-selector-box', target: 'quick-setting-metadata-preset', title: 'Choose and apply a catalog preset in Overview quick settings'},
      {id: 'enable-torrentio', target: 'quick-control-torrentio', title: 'Manage Torrentio in Overview quick settings'},
      {id: 'enable-dmm', target: 'quick-control-dmm', title: 'Manage Zilean in Overview quick settings'},
      {id: 'zilean-pause-scraping', target: 'quick-control-zilean-pause', title: 'Manage Zilean background imports in Overview quick settings'},
      {id: 'enable-remuxdb', target: 'quick-control-remuxdb', title: 'Manage RemuxDB in Overview quick settings'},
      {id: 'jellyfin-enabled', target: 'quick-control-jellyfin', title: 'Manage the Web Player bridge in Overview quick settings'},
      {id: 'aio-precache-next-episode', target: 'quick-control-precache', title: 'Manage episode pre-cache in Overview quick settings'}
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
        ['readiness', 'Readiness', ['readiness-output', 'refresh-search-status']],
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
    // These shells are now empty. Dialogs and setup progress remain outside all pages.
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
      if (id === 'health') id = 'telemetry';
      return doc.getElementById(id);
    }
    // Setup wizard: the three step cards live in #setup-form, each inside
    // a <details class="tool-group">. The stepper is the existing
    // #setup-section-nav (in nav order); Prev/Next are plain anchors to the
    // step hashes, so switching steps goes through showTarget and never
    // submits the form. A missing nav or a changed wrapper means the wizard
    // quietly does not engage rather than hiding the wrong thing.
    const setupSteps = [];
    const setupNav = doc.querySelector('.setup-section-nav');
    if (setupNav) {
      for (const link of setupNav.children) {
        if (link.tagName !== 'A') continue;
        const id = (link.getAttribute('href') || '').replace(/^#/, '');
        const card = id ? doc.getElementById(id) : null;
        const wrapper = card?.parentElement;
        if (!card || !wrapper || wrapper.tagName !== 'DETAILS' || !wrapper.classList.contains('tool-group')) continue;
        setupSteps.push({ id, card, wrapper, link });
      }
    }
    function showTarget(value, focus = false) {
      const target = targetFor(value);
      const page = target?.closest('[data-portal-page]');
      // Global status/dialog targets must not unexpectedly hide the current page.
      if (!page && value && value !== '#') return false;
      const active = page || pages.overview;
      for (const section of Object.values(pages)) section.hidden = section !== active;
      statusSummary.hidden = active === pages.overview;
      if (active === pages.setup) {
        // A target inside a step shows only that step; landing on Setup
        // itself (or on a part outside any step) shows all steps, so the
        // page still opens as the full form until a step is chosen.
        const stepCard = target?.closest('.setup-step-card');
        const activeStep = setupSteps.find(step => step.card === stepCard);
        for (const step of setupSteps) {
          step.wrapper.hidden = activeStep ? step !== activeStep : false;
          if (activeStep === step) step.link.setAttribute('aria-current', 'step');
          else step.link.removeAttribute('aria-current');
        }
      }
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
