// Every page: who is using HomeHub, the admin password, and the sidebar.
// page.js does the same job for page content that htmx brings in later.
(function(){
    const root = document.documentElement;
    const admin = window.HomeHubAdmin;

    function currentUser(){
        try { return localStorage.getItem('username') || ''; } catch(e) { return ''; }
    }
    // The same rule as can_modify on the server, which checks it again: the owner or the admin, never a blank name
    function mayChange(owner){
        const user = currentUser();
        return admin.isAdminName(user) || (!!user && user === owner);
    }

    // Fill in the user and show only what this person may do. Runs on the whole page, and on every piece
    // of page before htmx puts it in, so nothing appears and then disappears.
    function applyUserContext(scope){
        const area = scope || document;
        const user = currentUser();
        if (area === document) root.classList.toggle('is-admin', admin.isAdminName(user));
        area.querySelectorAll('input[type="hidden"][name="creator"], input[type="hidden"][name="user"], input[data-current-user]').forEach(function(input){
            input.value = user;
        });
        // data-owner: for the owner and the admin; data-not-owner: the note everybody else sees instead
        // data-also: a second person who may, such as the other side of a debt
        area.querySelectorAll('[data-owner]').forEach(function(el){
            el.hidden = !mayChange(el.dataset.owner) && !(el.dataset.also && mayChange(el.dataset.also));
        });
        area.querySelectorAll('[data-not-owner]').forEach(function(el){ el.hidden = mayChange(el.dataset.notOwner); });
        // data-for-user: something about one person, such as what they paid, shown to them only
        area.querySelectorAll('[data-for-user]').forEach(function(el){ el.hidden = el.dataset.forUser !== user; });
        area.querySelectorAll('select[data-current-user]').forEach(function(select){
            if (Array.from(select.options).some(function(option){ return option.value === user; })) select.value = user;
        });
        // Links to pages that read the user from the address. Only the query is set, so the link's own
        // path is never rebuilt from page text.
        area.querySelectorAll('a[data-user-link]').forEach(function(a){
            a.search = user ? '?user=' + encodeURIComponent(user) : '';
        });
    }

    function renderUser(){
        const avatar = document.getElementById('userAvatar');
        if (!avatar) return;
        const name = currentUser();
        avatar.textContent = (name || '?').trim().charAt(0).toUpperCase();
        avatar.style.setProperty('--person', personColour(name));
    }

    // The colour of a person, as person_colour in app/pages.py
    function personColour(name){
        const picked = readJson('memberColors', {})[name];
        if (picked) return 'var(' + picked.var + ')';
        const index = readJson('familyData', []).concat([admin.names[0]]).indexOf(name);
        return index === -1 ? 'var(--chart-other)' : 'var(--chart-' + (index % 8 + 1) + ')';
    }

    function readJson(id, fallback){
        try { return JSON.parse(document.getElementById(id).textContent) || fallback; } catch(e) { return fallback; }
    }

    window.HomeHub = {
        currentUser: currentUser,
        mayChange: mayChange,
        applyUserContext: applyUserContext,
        personColour: personColour,
        readJson: readJson,
    };

    // Forms with data-confirm ask before submitting (deletes). Capture phase, so this runs before htmx and page scripts.
    document.addEventListener('submit', function(ev){
        const form = ev.target;
        const message = form && form.getAttribute && form.getAttribute('data-confirm');
        if (!message) return;
        // Second pass, after the dialog was confirmed: let the submit through
        if (form._confirmed){ form._confirmed = false; return; }
        ev.preventDefault();
        ev.stopImmediatePropagation();
        const submitter = ev.submitter;
        confirmDialog({
            title: form.getAttribute('data-confirm-title') || '',
            message: message,
            confirmText: form.getAttribute('data-confirm-action') || t('Delete'),
            danger: form.getAttribute('data-confirm-style') !== 'plain',
        }).then(function(ok){
            if (!ok || !form.isConnected) return;
            form._confirmed = true;
            form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
            form._confirmed = false;
        });
    }, true);

    // Ask for the admin password; resolves true once the server unlocked this session
    function requestAdminUnlock(){
        return new Promise(function(resolve){
            const modal = document.getElementById('adminPasswordModal');
            const input = document.getElementById('adminPasswordInput');
            const error = document.getElementById('adminPasswordError');
            const form = document.getElementById('adminPasswordForm');
            const cancel = document.getElementById('adminPasswordCancel');
            if (!modal || !input || !form){ resolve(false); return; }
            const close = function(ok){
                modal.classList.add('hidden'); modal.classList.remove('flex');
                form.onsubmit = null; cancel.onclick = null; input.value = '';
                resolve(ok);
            };
            error.textContent = '';
            modal.classList.remove('hidden'); modal.classList.add('flex');
            input.focus();
            cancel.onclick = function(){ close(false); };
            form.onsubmit = async function(ev){
                ev.preventDefault();
                try {
                    const resp = await fetch('/admin/unlock', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ password: input.value })
                    });
                    const data = await resp.json().catch(function(){ return {}; });
                    if (resp.ok && data.ok){ admin.unlocked = true; close(true); return; }
                    error.textContent = data.error || t('Could not unlock admin.');
                } catch(e) {
                    error.textContent = t('Could not reach the server.');
                }
                input.value = ''; input.focus();
            };
        });
    }

    function userChanged(){
        renderUser();
        applyUserContext();
        document.dispatchEvent(new CustomEvent('user-switched', { detail: { user: currentUser() } }));
    }

    function showUserSelectModal(users){
        const modal = document.getElementById('userSelectModal');
        const input = document.getElementById('userSelectInput');
        const confirmBtn = document.getElementById('userSelectConfirm');
        if (!modal || !input || !confirmBtn) return;
        input.replaceChildren(...users.map(function(name){ return new Option(name, name); }));
        modal.classList.remove('hidden');
        modal.classList.add('flex');
        input.focus();
        confirmBtn.onclick = async function(){
            const selected = input.value;
            if (selected && admin.needsPassword(selected)){
                if (!(await requestAdminUnlock())) return;
                localStorage.setItem('username', selected);
                location.reload();
                return;
            }
            if (selected){
                localStorage.setItem('username', selected);
                const switcher = document.getElementById('userSwitcher');
                if (switcher) switcher.value = selected;
                userChanged();
            }
            modal.classList.add('hidden');
            modal.classList.remove('flex');
        };
    }

    function startUserSwitcher(){
        const switcher = document.getElementById('userSwitcher');
        if (!switcher) return;
        const users = [admin.names[0]].concat(readJson('familyData', []));
        switcher.replaceChildren(...users.map(function(name){ return new Option(name, name); }));
        const existing = currentUser();
        // Opened with ?user= naming the admin: ask for the admin password first (see base.html)
        const pending = admin.pendingUser;
        if (existing) switcher.value = existing;
        else if (!pending) showUserSelectModal(users);
        if (pending){
            requestAdminUnlock().then(function(ok){
                if (ok){ localStorage.setItem('username', pending); location.reload(); }
                else if (!currentUser()) showUserSelectModal(users);
            });
        }
        switcher.addEventListener('change', async function(){
            if (admin.needsPassword(this.value)){
                const target = this.value;
                if (!(await requestAdminUnlock())){ this.value = currentUser(); return; }
                localStorage.setItem('username', target);
                // Reload so every page script sees the unlocked admin
                location.reload();
                return;
            }
            if (admin.unlocked && !admin.isAdminName(this.value)){
                admin.unlocked = false;
                fetch('/admin/lock', { method: 'POST' }).catch(function(){});
            }
            localStorage.setItem('username', this.value);
            userChanged();
        });
    }

    function startSidebar(){
        const sidebar = document.getElementById('sidebar');
        if (!sidebar) return;
        const openBtn = document.getElementById('openSidebar');
        const closeBtn = document.getElementById('closeSidebar');
        const backdrop = document.getElementById('sidebarBackdrop');
        const desktop = window.matchMedia('(min-width: 768px)');
        // On a phone the sidebar is a drawer; closed, it must not take the focus
        function setOpen(open){
            sidebar.classList.toggle('is-open', open);
            sidebar.inert = !open && !desktop.matches;
            backdrop.classList.toggle('hidden', !open);
            openBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        }
        setOpen(false);
        desktop.addEventListener('change', function(){ setOpen(false); });
        openBtn.addEventListener('click', function(){ setOpen(true); closeBtn.focus(); });
        const close = function(){ setOpen(false); openBtn.focus(); };
        closeBtn.addEventListener('click', close);
        backdrop.addEventListener('click', close);
        // Search opens over the page, so the drawer is done
        sidebar.querySelector('a[data-search]').addEventListener('click', function(){ if (!desktop.matches) setOpen(false); });
        document.addEventListener('keydown', function(ev){
            if (ev.key === 'Escape' && sidebar.classList.contains('is-open')) close();
        });

        const collapse = document.getElementById('toggleCollapse');
        const label = function(){
            const collapsed = root.classList.contains('sidebar-collapsed');
            collapse.title = collapsed ? t('Expand sidebar') : t('Collapse sidebar');
            collapse.setAttribute('aria-label', collapse.title);
        };
        label();
        collapse.addEventListener('click', function(){
            const collapsed = root.classList.toggle('sidebar-collapsed');
            try { localStorage.setItem('ui:sidebarCollapsed', collapsed ? '1' : '0'); } catch(e) {}
            label();
        });
    }

    startUserSwitcher();
    renderUser();
    applyUserContext();
    startSidebar();
})();
