/* Player-only invitations use the existing AIOStreams profiles, never portal accounts. */
(() => {
  const section = document.getElementById('player-users');
  const list = document.getElementById('player-users-list');
  const status = document.getElementById('player-users-status');
  const form = document.getElementById('player-users-form');
  const nameInput = document.getElementById('player-user-name');
  const refresh = document.getElementById('player-users-refresh');
  if (!section || !list || !status || !form || !nameInput || !refresh) return;

  const countBadge = document.getElementById('player-users-count-badge');
  const toolbar = document.getElementById('player-users-toolbar');
  const searchInput = document.getElementById('player-users-search');
  const searchClear = document.getElementById('player-users-search-clear');
  const filterCount = document.getElementById('player-users-filter-count');
  const copyOwnerUuidBtn = document.getElementById('player-users-copy-owner-uuid');
  const peopleList = document.getElementById('people-list');
  const peopleStatusEl = document.getElementById('people-status');
  const peopleForm = document.getElementById('people-form');
  const peopleNameInput = document.getElementById('people-name');
  const peopleTierInput = document.getElementById('people-tier');
  const peopleRefreshBtn = document.getElementById('people-refresh');

  let busy = false;
  let loaded = false;
  let revision = null;
  let canManage = false;
  let canInvite = false;
  let currentUsers = [];
  let maxUsers = null;
  let searchQuery = '';

  const node = (tag, text, className) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
  };
  const button = (label, handler, extraClass = '') => {
    const cls = extraClass ? `text-button player-user-btn ${extraClass}` : 'text-button player-user-btn';
    const el = node('button', label, cls);
    el.type = 'button';
    el.addEventListener('click', handler);
    return el;
  };
  const setData = (el, key, value) => {
    if (!el || !el.dataset) return;
    if (value === undefined || value === null) delete el.dataset[key];
    else el.dataset[key] = String(value);
  };
  const safeInvite = value => {
    if (typeof value !== 'string' || !value) return null;
    try {
      const url = new URL(value);
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return null;
      return url.href;
    } catch { return null; }
  };
  const setBusy = value => {
    busy = value;
    section.setAttribute('aria-busy', String(value));
    for (const el of section.querySelectorAll('button, input')) el.disabled = value;
    for (const el of form.querySelectorAll('input, button[type="submit"]')) el.disabled = value || !canInvite;
    if (searchInput) searchInput.disabled = value || currentUsers.length === 0;
    if (searchClear) searchClear.disabled = value || !searchQuery;
  };
  const isSectionVisible = () => {
    if (section.hidden) return false;
    const page = section.closest?.('[data-portal-page]');
    if (page && page.hidden) return false;
    const panel = section.closest?.('[data-page-panel]');
    if (panel && panel.hidden) return false;
    return true;
  };
  const clearStatus = () => {
    status.replaceChildren();
    setData(status, 'state', null);
  };
  const setStatusState = state => {
    setData(status, 'state', state);
  };

  function showInlineCopyFeedback(btn, feedbackEl, message) {
    if (feedbackEl) {
      feedbackEl.textContent = message;
      setData(feedbackEl, 'copied', 'true');
    }
    setData(btn, 'copied', 'true');
    if (typeof setTimeout === 'function') {
      if (btn && btn._copyTimer) clearTimeout(btn._copyTimer);
      const timer = setTimeout(() => {
        if (feedbackEl && feedbackEl.textContent === message) {
          feedbackEl.textContent = '';
          setData(feedbackEl, 'copied', null);
        }
        setData(btn, 'copied', null);
      }, 2200);
      if (btn) btn._copyTimer = timer;
    }
  }

  async function copyValue(value, toastMessage, inlineLabel, event, feedbackEl) {
    const btn = event?.currentTarget || null;
    try {
      const result = await Promise.resolve(copyToClipboard(value, toastMessage, btn));
      if (result !== false) {
        showInlineCopyFeedback(btn, feedbackEl, inlineLabel);
      }
      return result;
    } catch {
      return false;
    }
  }

  function updateSummaryBadge(users) {
    if (!countBadge) return;
    if (!loaded && users.length === 0) {
      countBadge.textContent = 'Open to load';
      setData(countBadge, 'state', 'idle');
      return;
    }
    const count = users.length;
    const limitSuffix = typeof maxUsers === 'number' && maxUsers > 0 ? ` / ${maxUsers}` : '';
    const noun = count === 1 && !limitSuffix ? 'profile' : 'profiles';
    countBadge.textContent = `${count}${limitSuffix} ${noun}`;
    if (!canInvite) setData(countBadge, 'state', 'disabled');
    else setData(countBadge, 'state', count === 0 ? 'empty' : 'ready');
  }

  function matchesFilter(user, normalizedQuery) {
    if (!normalizedQuery) return true;
    const parts = [
      user.name,
      user.id,
      user.isolated ? 'invited isolated' : 'household',
      user.hasPin === true ? 'pin configured' : (user.hasPin === false ? 'no pin' : ''),
      user.history === 'shared' ? 'shared owner history' : (user.history === 'own' ? 'separate history' : '')
    ];
    return parts.join(' ').toLowerCase().includes(normalizedQuery);
  }

  function renderEmptyState(filteredEmpty) {
    const empty = node('div', undefined, filteredEmpty ? 'player-users-empty player-users-empty--filtered' : 'player-users-empty');
    if (filteredEmpty) {
      empty.append(
        node('strong', 'No matching player profiles', 'player-users-empty-title'),
        node('p', `No profiles match "${searchQuery.trim()}".`, 'field-help'),
        button('Clear filter', () => {
          searchQuery = '';
          if (searchInput) searchInput.value = '';
          renderUsers(currentUsers);
        })
      );
    } else {
      empty.append(
        node('strong', 'No extra player profiles yet', 'player-users-empty-title'),
        node('p', 'Add a name above. They get their own watch history and a one-time PIN.', 'field-help')
      );
    }
    list.append(empty);
  }

  function renderUsers(users) {
    const validUsers = users.filter(u => u && typeof u.id === 'string' && typeof u.name === 'string');
    updateSummaryBadge(validUsers);
    if (toolbar) toolbar.hidden = validUsers.length === 0;
    if (searchClear) searchClear.hidden = !searchQuery.trim();
    if (searchInput) searchInput.disabled = busy || validUsers.length === 0;

    const normalized = searchQuery.trim().toLowerCase();
    const filtered = normalized ? validUsers.filter(u => matchesFilter(u, normalized)) : validUsers;
    if (filterCount) {
      filterCount.textContent = normalized ? `Showing ${filtered.length} of ${validUsers.length}` : '';
    }

    list.replaceChildren();
    if (!validUsers.length) {
      renderEmptyState(false);
      return;
    }
    if (!filtered.length) {
      renderEmptyState(true);
      return;
    }

    for (const user of filtered) {
      const row = node('div', undefined, 'player-user-row');
      setData(row, 'isolated', user.isolated ? 'true' : 'false');
      row.append(node('strong', user.name, 'player-user-name'));

      const meta = node('div', undefined, 'player-user-meta');
      const typeBadge = node('span', user.isolated ? 'Invited profile' : 'Household profile', 'player-user-badge player-user-badge--type');
      setData(typeBadge, 'kind', user.isolated ? 'isolated' : 'household');
      meta.append(typeBadge);

      if (typeof user.hasPin === 'boolean') {
        const pinBadge = node('span', user.hasPin ? 'PIN configured' : 'No PIN set', 'player-user-badge player-user-badge--pin');
        setData(pinBadge, 'state', user.hasPin ? 'configured' : 'missing');
        meta.append(pinBadge);
      }

      if (user.history === 'shared' || user.history === 'own') {
        const historyBadge = node('span', user.history === 'shared' ? 'Shared owner history' : 'Separate history', 'player-user-badge player-user-badge--history');
        setData(historyBadge, 'history', user.history);
        meta.append(historyBadge);
      }

      const idChip = node('code', user.id, 'player-user-id-chip');
      idChip.title = 'Profile ID (UUID or alias)';
      meta.append(idChip);

      const rowFeedback = node('span', '', 'player-user-copy-feedback');
      rowFeedback.setAttribute('role', 'status');
      rowFeedback.setAttribute('aria-live', 'polite');

      const actions = node('div', undefined, 'player-user-actions');
      const invite = safeInvite(user.inviteUrl);
      const serverUrl = safeInvite(user.serverUrl);

      if (invite) {
        actions.append(button('Copy invite link', e => copyValue(invite, 'Player invite link copied.', 'Invite link copied ✓', e, rowFeedback), 'player-user-btn--primary'));
        const openPlayer = node('a', 'Open Web Player ↗', 'player-user-btn player-user-btn--link');
        openPlayer.href = invite;
        openPlayer.target = '_blank';
        openPlayer.rel = 'noopener noreferrer';
        actions.append(openPlayer);
      } else {
        row.append(node('span', 'Invite link unavailable', 'field-help player-user-note'));
      }

      if (serverUrl) {
        actions.append(button('Copy server URL', e => copyValue(serverUrl, 'Player Jellyfin server URL copied.', 'Server URL copied ✓', e, rowFeedback), 'player-user-btn--secondary'));
      }

      if (user.isolated) {
        const copyIdBtn = button('Copy profile ID', e => copyValue(user.id, 'Profile ID copied. Use in UUID or alias if prompted.', 'Profile ID copied ✓', e, rowFeedback), 'player-user-btn--secondary');
        copyIdBtn.title = 'Copy profile ID for UUID or alias';
        actions.append(copyIdBtn);
      }

      if (user.isolated && canManage) {
        if (canInvite) {
          actions.append(button('Reset PIN', () => mutate({action: 'reset_pin', id: user.id})));
          actions.append(button('Replace link', () => {
            if (!busy && window.confirm(`Replace the invite link for ${user.name}? Their previous link will stop working.`)) {
              return mutate({action: 'replace_link', id: user.id});
            }
          }));
        }
        actions.append(button('Remove access', () => {
          if (!busy && window.confirm(`Remove player access for ${user.name}? Existing devices can take up to 30 seconds to sign out.`)) return mutate({action: 'remove', id: user.id});
        }, 'player-user-btn--danger'));
      } else {
        row.append(node('span', 'Manage this profile in AIOStreams.', 'field-help player-user-note'));
      }

      const access = node('details', undefined, 'player-user-access');
      access.append(node('summary', 'Access & privacy'));
      access.append(node('p', user.isolated ? 'Separate player sign-in. Uses the providers and catalogs assigned to this profile.' : 'Household profile. Manage its access in AIOStreams.', 'field-help'));
      access.append(node('p', user.history === 'shared' ? 'History: shared with the owner, including trackers and Continue Watching.' : 'History: separate from the owner.', 'field-help'));
      access.append(node('p', 'This player invitation does not grant access to the portal, AIOStreams configuration, or AIOMetadata administration.', 'field-help'));
      if (user.isolated && canInvite && ['own', 'shared'].includes(user.history)) {
        const next = user.history === 'shared' ? 'own' : 'shared';
        access.append(button(next === 'own' ? 'Use separate history' : 'Share owner history', () => {
          if (busy) return;
          if (next === 'shared' && !window.confirm(`Allow ${user.name} to view and change the owner's watch history, Continue Watching and trackers? Keep separate history for guests.`)) return;
          return mutate({action: 'set_history', id: user.id, history: next});
        }));
      }
      const manage = node('a', 'Manage catalogs and service accounts', 'text-button player-user-btn player-user-btn--link');
      manage.href = '#integrations';
      const configure = node('a', 'Configure player', 'text-button player-user-btn player-user-btn--link');
      configure.href = '#jellyfin-enabled';
      access.append(manage, configure);

      row.append(meta, rowFeedback, actions, access);
      list.append(row);
    }
  }

  function acceptResponse(res) {
    if (res?.success !== true || !Array.isArray(res.users)) throw new Error('Could not load player users. Try again after setup completes.');
    revision = res.revision;
    canManage = typeof revision === 'string';
    canInvite = canManage && res.enabled === true && res.pinSignInEnabled === true;
    maxUsers = typeof res.maxUsers === 'number' ? res.maxUsers : null;
    currentUsers = res.users;
    loaded = true;
    renderUsers(currentUsers);
    if (Array.isArray(res.people)) renderPeople(res.people);
    else if (peopleList) loadPeople();
  }

  async function loadUsers() {
    if (busy) return;
    clearStatus();
    setStatusState('loading');
    status.textContent = 'Loading player users…';
    setBusy(true);
    try {
      acceptResponse(await api('/api/player-users'));
      clearStatus();
      if (!canInvite) {
        setStatusState('warning');
        status.textContent = 'Invitations need PIN sign-in enabled. Update and recreate AIOStreams, then refresh.';
      }
    } catch (error) {
      setStatusState('error');
      status.textContent = error.message || 'Could not load player users.';
    } finally { setBusy(false); }
  }

  async function mutate(payload) {
    if (busy || !canManage || !revision || (payload.action !== 'remove' && !canInvite)) return;
    clearStatus();
    setStatusState('loading');
    status.textContent = 'Saving player access…';
    setBusy(true);
    try {
      const res = await api('/api/player-users', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({...payload, expectedRevision: revision})
      });
      acceptResponse(res);
      if (payload.action === 'create') nameInput.value = '';
      clearStatus();
      // Do not retain the PIN in application state, storage, or list responses.
      // Closing this section or taking another action removes the one-time display.
      const statusFeedback = node('span', '', 'player-user-copy-feedback');
      statusFeedback.setAttribute('role', 'status');
      statusFeedback.setAttribute('aria-live', 'polite');
      const invite = safeInvite(res.inviteUrl);
      if (isSectionVisible() && typeof res.pin === 'string' && /^\d{6,12}$/.test(res.pin)) {
        setStatusState('pin');
        status.append(node('span', 'PIN — copy it now: '), node('strong', res.pin, 'player-users-pin-value'));
        status.append(button('Copy PIN', e => copyValue(res.pin, 'Player PIN copied.', 'PIN copied ✓', e, statusFeedback), 'player-user-btn--primary'));
        if (invite) status.append(button('Copy invite link', e => copyValue(invite, 'Player invite link copied.', 'Invite link copied ✓', e, statusFeedback)));
        status.append(statusFeedback);
        status.append(node('span', ' Share the invite link and PIN with this person. This PIN is shown only now.', 'field-help'));
      } else {
        setStatusState('success');
        status.textContent = payload.action === 'remove' ? 'Player access removed. Existing sessions may take up to 30 seconds to stop working.' : 'Player access updated.';
        if (isSectionVisible() && invite) {
          status.append(button('Copy invite link', e => copyValue(invite, 'Player invite link copied.', 'Invite link copied ✓', e, statusFeedback), 'player-user-btn--primary'));
          status.append(statusFeedback);
        }
      }
    } catch (error) {
      loaded = false;
      canManage = false;
      canInvite = false;
      revision = null;
      setStatusState('error');
      status.textContent = (error.message || 'Could not update player access.') + ' Select Refresh before another change.';
    } finally { setBusy(false); }
  }

  let peopleBusy = false;
  let currentPeople = [];

  function renderPeople(people) {
    if (!peopleList) return;
    currentPeople = (Array.isArray(people) ? people : []).filter(p => p && typeof p.id === 'string' && typeof p.name === 'string');
    peopleList.replaceChildren();
    if (!currentPeople.length) {
      peopleList.append(node('p', 'No person profiles yet. Add one above to create a short /u/username link.', 'field-help'));
      return;
    }
    for (const person of currentPeople) {
      const row = node('div', undefined, 'player-user-row people-row');
      row.append(node('strong', person.name, 'player-user-name'));
      const meta = node('div', undefined, 'player-user-meta');
      const tierBadge = node('span', person.tier === 'customizer' ? 'Customizer' : 'Locked', 'player-user-badge player-user-badge--type');
      setData(tierBadge, 'kind', person.tier === 'customizer' ? 'customizer' : 'locked');
      meta.append(tierBadge);
      if (person.alias) meta.append(node('code', '/' + person.alias, 'player-user-id-chip'));
      const feedback = node('span', '', 'player-user-copy-feedback');
      feedback.setAttribute('role', 'status');
      feedback.setAttribute('aria-live', 'polite');
      const actions = node('div', undefined, 'player-user-actions');
      const web = safeInvite(person.aliasWebPlayerUrl) || safeInvite(person.webPlayerUrl);
      const install = safeInvite(person.aliasManifestUrl) || safeInvite(person.manifestUrl);
      const configure = safeInvite(person.aliasConfigureUrl);
      if (web) {
        const openPlayer = node('a', 'Open Web Player ↗', 'player-user-btn player-user-btn--link');
        openPlayer.href = web;
        openPlayer.target = '_blank';
        openPlayer.rel = 'noopener noreferrer';
        actions.append(openPlayer);
      }
      if (install) {
        actions.append(button(person.alias ? 'Copy short install link' : 'Copy install link', e => copyValue(install, 'Install link copied.', 'Install link copied ✓', e, feedback), 'player-user-btn--primary'));
      }
      if (configure) {
        actions.append(button('Copy configure link', e => copyValue(configure, 'Configure link copied.', 'Configure link copied ✓', e, feedback), 'player-user-btn--secondary'));
      } else if (safeInvite(person.webPlayerUrl)) {
        actions.append(button('Copy web player link', e => copyValue(safeInvite(person.webPlayerUrl), 'Web player link copied.', 'Web player link copied ✓', e, feedback), 'player-user-btn--secondary'));
      }
      actions.append(button('Remove person', () => {
        if (!peopleBusy && window.confirm(`Remove ${person.name}'s profile? Their links stop working.`)) {
          return peopleMutate({action: 'delete', id: person.id});
        }
      }, 'player-user-btn--danger'));
      row.append(meta, feedback, actions);
      peopleList.append(row);
    }
  }

  function setPeopleStatus(text, state) {
    if (!peopleStatusEl) return;
    peopleStatusEl.textContent = text || '';
    setData(peopleStatusEl, 'state', state || null);
  }

  async function loadPeople() {
    if (peopleBusy || !peopleList) return;
    try {
      const res = await api('/api/people');
      if (res?.success !== true) throw new Error('Could not load people profiles. Complete setup, then refresh.');
      renderPeople(res.people);
    } catch (error) {
      setPeopleStatus(error.message || 'Could not load people profiles.', 'error');
    }
  }

  async function peopleMutate(payload) {
    if (peopleBusy) return;
    peopleBusy = true;
    setPeopleStatus('Saving person profile…', 'loading');
    try {
      const res = await api('/api/people', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
      });
      if (res?.success !== true) {
        throw new Error(res?.error || 'Could not update person profile.');
      }
      if (Array.isArray(res.people)) renderPeople(res.people);
      if (payload.action === 'create' && peopleNameInput) peopleNameInput.value = '';
      setPeopleStatus(payload.action === 'delete' ? 'Person removed.' : 'Person profile ready — copy their install link.', 'success');
    } catch (error) {
      setPeopleStatus(error.message || 'Could not update person profile.', 'error');
    } finally { peopleBusy = false; }
  }

  if (peopleForm) {
    peopleForm.addEventListener('submit', event => {
      event.preventDefault();
      if (peopleBusy) return;
      const name = (peopleNameInput?.value || '').trim();
      if (!name || name.length > 32) {
        setPeopleStatus('Enter a name between 1 and 32 characters.', 'error');
        if (peopleNameInput) peopleNameInput.focus();
        return;
      }
      return peopleMutate({action: 'create', name, tier: peopleTierInput?.value === 'customizer' ? 'customizer' : 'locked'});
    });
  }
  if (peopleRefreshBtn) peopleRefreshBtn.addEventListener('click', loadPeople);

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (busy) return;
    const name = nameInput.value.trim();
    if (!name || name.length > 32) {
      setStatusState('error');
      status.textContent = 'Enter a name between 1 and 32 characters.';
      nameInput.focus();
      return;
    }
    return mutate({action: 'create', name});
  });

  if (searchInput) {
    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value;
      renderUsers(currentUsers);
    });
  }
  if (searchClear) {
    searchClear.addEventListener('click', () => {
      searchQuery = '';
      if (searchInput) {
        searchInput.value = '';
        searchInput.focus();
      }
      renderUsers(currentUsers);
    });
  }
  if (copyOwnerUuidBtn) {
    copyOwnerUuidBtn.addEventListener('click', e => {
      if (typeof window.copyPlayerCred === 'function') {
        window.copyPlayerCred('user', e.currentTarget);
      } else {
        setStatusState('warning');
        status.textContent = 'Finish setup and open Addon Hub to copy your owner player UUID.';
      }
    });
  }

  const syncVisibility = () => {
    if (isSectionVisible()) {
      if (!loaded) return loadUsers();
    } else {
      clearStatus();
    }
  };
  refresh.addEventListener('click', loadUsers);
  document.addEventListener?.('portal:navigation', syncVisibility);
  document.getElementById('open-player-users')?.addEventListener('click', () => {
    if (!loaded) loadUsers();
  });
  setBusy(false);
  if (document.documentElement?.classList?.contains('portal-navigation-enabled') && isSectionVisible()) {
    loadUsers();
  }
})();
