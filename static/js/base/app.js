        
        (function(){
            const wrap = document.getElementById('globalFlashWrap');
            if(!wrap) return;
            const msgs = Array.from(wrap.querySelectorAll('.px-3, .flash-msg'));
            if(!msgs.length){ wrap.remove(); return; }
            const classify = (el)=>{
                const cls = el.className;
                if(/green/i.test(cls)) return 'success';
                if(/red/i.test(cls)) return 'error';
                if(/yellow|amber/i.test(cls)) return 'info';
                return 'info';
            };
            msgs.forEach((el,i)=>{
                const text = (el.textContent||'').trim();
                setTimeout(()=>{ if(window.globalToast && text) globalToast(text, classify(el)); }, i*60);
            });            
            setTimeout(()=>wrap.remove(), msgs.length*70 + 200);
        })();        
        // A change that can be taken back: a toast with an Undo button for 20 seconds (the server's UNDO_SECONDS).
        // Undoing reloads the page, which then shows the server's "Change undone." message.
        window.undoToast = function(message, token, type, seconds){
            if (!token) return globalToast(message, type || 'success');
            return globalToast(message, type || 'success', {
                duration: (seconds || 20) * 1000,
                action: { label: t('Undo'), onClick: function(){
                    fetch('/undo/' + encodeURIComponent(token), { method: 'POST' })
                        .then(function(resp){ return resp.json().catch(function(){ return {}; }); })
                        .then(function(data){
                            if (data.ok) location.reload();
                            else globalToast(data.error || t('Could not undo that change.'), 'error');
                        })
                        .catch(function(){ globalToast(t('Could not reach the server.'), 'error'); });
                } }
            });
        };
        // Changes made by a form post arrive with their token in the page
        (function(){
            let offers = [];
            try { offers = JSON.parse(document.getElementById('undoOffers')?.textContent || '[]'); } catch(e) { offers = []; }
            offers.forEach(function(offer){
                if (offer && offer.token) undoToast(offer.message || '', offer.token, offer.type, offer.seconds);
            });
        })();
        // Forms with data-confirm ask before submitting (deletes). Capture phase runs before page handlers.
        document.addEventListener('submit', function(ev){
            const form = ev.target;
            const msg = form && form.getAttribute && form.getAttribute('data-confirm');
            if (!msg) return;
            // Second pass, after the dialog was confirmed: let the submit through
            if (form.dataset.confirmed){ delete form.dataset.confirmed; return; }
            ev.preventDefault();
            ev.stopImmediatePropagation();
            const submitter = ev.submitter;
            confirmDialog({ message: msg, confirmText: form.getAttribute('data-confirm-action') || t('Delete'), danger: true }).then(function(ok){
                if (!ok) return;
                form.dataset.confirmed = '1';
                if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
                else form.submit();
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
                    try{
                        const resp = await fetch('/admin/unlock', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ password: input.value })
                        });
                        const data = await resp.json().catch(function(){ return {}; });
                        if (resp.ok && data.ok){ window.HomeHubAdmin.unlocked = true; close(true); return; }
                        error.textContent = data.error || t('Could not unlock admin.');
                    }catch(e){
                        error.textContent = t('Could not reach the server.');
                    }
                    input.value = ''; input.focus();
                };
            });
        }
        function showUserSelectModal(users){
            const modal = document.getElementById('userSelectModal');
            const input = document.getElementById('userSelectInput');
            const confirmBtn = document.getElementById('userSelectConfirm');
            if (!modal || !input || !confirmBtn) return;
            input.innerHTML = '';
            users.forEach(u => {
                const opt = document.createElement('option');
                opt.value = u; opt.textContent = u; input.appendChild(opt);
            });
            modal.classList.remove('hidden');
            modal.classList.add('flex');
            confirmBtn.onclick = async function(){
                const selected = input.value;
                if (selected && window.HomeHubAdmin.needsPassword(selected)){
                    if (!(await requestAdminUnlock())) return;
                    localStorage.setItem('username', selected);
                    location.reload();
                    return;
                }
                if (selected){
                    localStorage.setItem('username', selected);
                    const switcher = document.getElementById('userSwitcher');
                    if (switcher){ switcher.value = selected; }
                    renderWelcome();
                    applyUserContext();
                }
                modal.classList.add('hidden');
                modal.classList.remove('flex');
            };
        }
        // Ensure a username is stored in localStorage; initialize after DOM is ready
        document.addEventListener('DOMContentLoaded', async function(){

            if (window.HomeHubTelegramAuthReady) {
                const authOk = await window.HomeHubTelegramAuthReady;
        
                if (window.HomeHubTelegramAuthRequired && !authOk) {
                    document.body.innerHTML = `
                        <main style="padding:40px;text-align:center">
                            <h2>Telegram authentication failed</h2>
                            <p>Open HomeHub from the Telegram bot.</p>
                        </main>
                    `;
                    return;
                }
            }
            const switcher = document.getElementById('userSwitcher');
            const telegramLocked =
                window.HomeHubTelegramAuthenticated === true;
            if (switcher){
                const familyEl = document.getElementById('familyData');
                let family = [];
                try { family = JSON.parse(familyEl?.textContent || '[]'); } catch(e) { family = []; }
                const adminName = window.HomeHubAdmin.names[0];
                const users = [adminName, ...family];
                switcher.innerHTML = '';
                users.forEach(u => {
                    const opt = document.createElement('option');
                    opt.value = u; opt.textContent = u;
                    switcher.appendChild(opt);
                });
                if (telegramLocked) {
                    switcher.disabled = true;
                
                    const userChip = switcher.closest('.user-chip');
                
                    if (userChip) {
                        userChip.classList.add('hidden');
                    }
                }
                const existing = localStorage.getItem('username');
                // Opened with ?user= naming the admin: ask for the admin password first (see base.html)
                const pending = window.HomeHubAdmin.pendingUser;
                if (existing){
                    switcher.value = existing;
                } else if (!pending) {
                    // Show first-run user selection modal now that DOM is ready
                    showUserSelectModal(users);
                }
                if (pending){
                    requestAdminUnlock().then(function(ok){
                        if (ok){ localStorage.setItem('username', pending); location.reload(); }
                        else if (!localStorage.getItem('username')) showUserSelectModal(users);
                    });
                }
                if (!telegramLocked) {
                    switcher.addEventListener('change', async function(){
                    const admin = window.HomeHubAdmin;
                    if (admin.needsPassword(this.value)){
                        const target = this.value;
                        const previous = localStorage.getItem('username') || '';
                        if (!(await requestAdminUnlock())){ this.value = previous; return; }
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
                    renderWelcome();
                    applyUserContext();
                    // Notify page-level listeners to update UI without refresh
                    document.dispatchEvent(new CustomEvent('user-switched', { detail: { user: this.value }}));
                    });
                }
            }
            renderWelcome();
            applyUserContext();
            // Sidebar toggles
            const sidebar = document.getElementById('sidebar');
            const COLLAPSE_KEY = 'ui:sidebarCollapsed';
            const rootEl = document.documentElement;
            const openBtn = document.getElementById('openSidebar');
            const backdrop = document.getElementById('sidebarBackdrop');
            const isMobile = ()=> !window.matchMedia('(min-width: 768px)').matches;
            function setSidebarOpen(open){
                sidebar.classList.toggle('-translate-x-full', !open);
                backdrop?.classList.toggle('hidden', !open);
                openBtn?.setAttribute('aria-expanded', open ? 'true' : 'false');
                if (open){ document.getElementById('closeSidebar')?.focus(); }
                else if (isMobile() && sidebar.contains(document.activeElement)){ openBtn?.focus(); }
            }
            openBtn?.addEventListener('click', ()=> setSidebarOpen(true));
            document.getElementById('closeSidebar')?.addEventListener('click', ()=> setSidebarOpen(false));
            backdrop?.addEventListener('click', ()=> setSidebarOpen(false));
            document.addEventListener('keydown', (e)=>{
                if (e.key === 'Escape' && isMobile() && !sidebar.classList.contains('-translate-x-full')) setSidebarOpen(false);
            });
            document.querySelectorAll('#sidebarNav a').forEach(a=> a.addEventListener('click', ()=>{ if (isMobile()) setSidebarOpen(false); }));
            // Desktop collapse/expand
            const collapseIcon = document.getElementById('collapseIcon');
            function applyCollapsedState(collapsed){
                const isCollapsed = !!collapsed;
                if(window.matchMedia('(min-width: 768px)').matches){
                    sidebar.classList.toggle('collapsed', isCollapsed);
                }
                // Keep root hint in sync for next load (used to avoid flash)
                rootEl.classList.toggle('prefers-sidebar-collapsed', isCollapsed);
                if(collapseIcon){ collapseIcon.className = 'fa-solid '+(isCollapsed ? 'fa-angles-right' : 'fa-angles-left'); }
                const btn = document.getElementById('toggleCollapse');
                if(btn){ btn.title = isCollapsed ? t('Expand sidebar') : t('Collapse sidebar'); }
            }
            // Initialize from saved preference
            try{ const saved = localStorage.getItem(COLLAPSE_KEY); applyCollapsedState(saved==='1'||saved==='true'); }catch(e){}
            document.getElementById('toggleCollapse')?.addEventListener('click', ()=>{
                if(window.matchMedia('(min-width: 768px)').matches){
                    const willCollapse = !sidebar.classList.contains('collapsed');
                    applyCollapsedState(willCollapse);
                    try{ localStorage.setItem(COLLAPSE_KEY, willCollapse ? '1' : '0'); }catch(e){}
                }
            });
        });
        function renderWelcome(){
            const name = localStorage.getItem('username') || '';
            const d = new Date();
            const ds = d.toLocaleString(window.I18N.locale);
            const welcome = document.getElementById('welcome');
        
            if (welcome) {
                if (window.HomeHubTelegramAuthenticated && name) {
                    welcome.textContent = `${name}, добро пожаловать в Lavrik home!`;
                } else {
                    welcome.textContent = name
                        ? t('Welcome, {name}! — {date}', { name: name, date: ds })
                        : ds;
                }
            }
        
            const avatar = document.getElementById('userAvatar');
            if (avatar) {
                avatar.textContent = (name || '?').trim().charAt(0).toUpperCase();
            }
        }
        function applyUserContext(){
            const current = localStorage.getItem('username') || '';
            const adminName = window.HomeHubAdmin.names[0];
            const allowed = (creator) => (current === creator || current === adminName || current === 'Administrator' || current === 'admin');
            // hidden inputs
            document.querySelectorAll('input[name="creator"]').forEach(function(i){ i.value = current; });
            document.querySelectorAll('input[name="user"]').forEach(function(i){ i.value = current; });
            // delete button visibility where data-creator is available
            document.querySelectorAll('.delete-form').forEach(f => {
                const creator = f.getAttribute('data-creator');
                f.style.display = allowed(creator) ? '' : 'none';
            });
            // edit controls visibility where data-creator is available
            document.querySelectorAll('.edit-btn[data-creator], .editable-owner-only[data-creator]').forEach(el => {
                const creator = el.getAttribute('data-creator');
                el.style.display = allowed(creator) ? '' : 'none';
            });
            // Links to pages that read the user from the address (the sidebar's admin links), like the forms' hidden user field
            // Only the query is set, so the link's own path is never rebuilt from page text
            document.querySelectorAll('a[data-user-link]').forEach(function(a){
                a.search = current ? '?user=' + encodeURIComponent(current) : '';
            });
            // Admin-only blocks (the server checks again on submit)
            document.querySelectorAll('.admin-only').forEach(el => {
                el.style.display = (current === adminName || current === 'Administrator' || current === 'admin') ? '' : 'none';
            });
            // Notice editor visibility if present
            const nf = document.getElementById('noticeForm');
            if (nf){
                const isAdmin = (current === adminName || current === 'Administrator' || current === 'admin');
                nf.style.display = isAdmin ? '' : 'none';
                const userField = nf.querySelector('input[name="user"]');
                if (userField) userField.value = current;
            }
        }
        // renderWelcome/applyUserContext are invoked from DOMContentLoaded
        document.addEventListener('DOMContentLoaded', function () {
            const title = document.getElementById('homeWelcomeTitle');
        
            if (!title || !window.HomeHubTelegramAuthenticated) return;
        
            const name = localStorage.getItem('username');
        
            if (name) {
                title.textContent = `${name}, добро пожаловать в ${title.textContent.trim()}!`;
            }
        });
