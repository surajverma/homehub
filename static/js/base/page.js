// Page content that htmx keeps up to date (docs/design-rules.md).
//   HomeHub.onPage(fn)  runs fn now and after every update of #page
//   HomeHub.open(url)   shows another view of this page, updated in place like a boosted link
//   HomeHub.refresh()   asks the server for the page again and updates it in place
(function(){
    const root = document.documentElement;
    const listeners = [];

    HomeHub.onPage = function(fn){ listeners.push(fn); fn(); };

    function here(){ return location.pathname + location.search; }
    HomeHub.open = async function(address){
        await htmx.ajax('GET', address, { target: '#page', swap: 'outerMorph transition:true' });
        if (address !== here()) history.pushState({ htmx: true }, '', address);
    };
    HomeHub.refresh = function(){ return HomeHub.open(here()); };

    // Buttons with data-copy="text", or data-copy-from="id" for the text of another element
    document.addEventListener('click', async function(ev){
        const button = ev.target.closest('[data-copy], [data-copy-from]');
        if (!button) return;
        const source = document.getElementById(button.dataset.copyFrom || '');
        const done = await copyText(source ? source.value || source.textContent : button.dataset.copy);
        if (!done && source) getSelection().selectAllChildren(source);
        globalToast(done ? t('Copied') : t('Select the text and copy it.'), done ? 'success' : 'info');
    });
    async function copyText(text){
        try { await navigator.clipboard.writeText(text); return true; } catch(e) {}
        // Browsers offer the clipboard only over https, which a home network rarely has
        const field = document.createElement('textarea');
        field.value = text;
        field.style.cssText = 'position:fixed;opacity:0';
        document.body.append(field);
        field.select();
        let done = false;
        try { done = document.execCommand('copy'); } catch(e) {}
        field.remove();
        return done;
    }

    // Uploads are normal page loads; the button says that one is on its way (data-busy)
    document.addEventListener('submit', function(ev){
        const text = ev.target.dataset.busy;
        if (!text || ev.defaultPrevented) return;
        const button = ev.target.querySelector('button[type="submit"]');
        button.dataset.label = button.textContent;
        button.lastChild.textContent = text;
        button.classList.add('is-busy');
    });

    // A search or filter form with data-live is sent as soon as something is chosen, and shortly after typing stops
    let typing = 0;
    document.addEventListener('change', function(ev){
        if (ev.target.matches('form[data-live] select')) ev.target.form.requestSubmit();
    });
    document.addEventListener('input', function(ev){
        if (!ev.target.matches('form[data-live] input[type="search"]')) return;
        const form = ev.target.form;
        clearTimeout(typing);
        typing = setTimeout(function(){ if (form.isConnected) form.requestSubmit(); }, 350);
    });

    // The page as it was, brought back by the back button
    window.addEventListener('pageshow', function(ev){
        if (ev.persisted) document.querySelectorAll('.is-busy').forEach(function(button){
            button.classList.remove('is-busy');
            button.lastChild.textContent = button.dataset.label;
        });
    });

    // The back button goes back through what was opened (a recipe, another month, a filter). Saving a form, or
    // cancelling it, takes the place of the view with the form instead.
    document.addEventListener('htmx:before:history:update', function(ev){
        const link = ev.detail.sourceElement;
        if (link.matches('a') && !link.closest('form') && ev.detail.history.path !== here()) ev.detail.history.type = 'push';
    });

    // A change that can be taken back: a toast with an Undo button for 20 seconds (the server's UNDO_SECONDS).
    window.undoToast = function(message, token, type, seconds){
        if (!token) return globalToast(message, type || 'success');
        return globalToast(message, type || 'success', {
            duration: (seconds || 20) * 1000,
            action: { label: t('Undo'), onClick: function(){
                fetch('/undo/' + encodeURIComponent(token), { method: 'POST' })
                    .then(function(resp){ return resp.json().catch(function(){ return {}; }); })
                    .then(function(data){
                        if (!data.ok){ globalToast(data.error || t('Could not undo that change.'), 'error'); return; }
                        // The updated page brings the server's "Change undone." message with it
                        HomeHub.refresh();
                        document.dispatchEvent(new CustomEvent('change-undone'));
                    })
                    .catch(function(){ globalToast(t('Could not reach the server.'), 'error'); });
            } }
        });
    };

    // Shows the messages that came with the page (_messages.html); true when one of them is an error
    function showMessages(){
        let failed = false;
        document.querySelectorAll('#page > .page-messages, #page > .undo-offers').forEach(function(node){
            let list = [];
            try { list = JSON.parse(node.textContent) || []; } catch(e) {}
            const undo = node.classList.contains('undo-offers');
            node.remove();
            list.forEach(function(entry){
                if (undo){
                    if (entry && entry.token) undoToast(entry.message || '', entry.token, entry.type, entry.seconds);
                    return;
                }
                if (entry[0] === 'error') failed = true;
                globalToast(entry[1], entry[0]);
            });
        });
        return failed;
    }
    showMessages();

    // <details data-remember="key"> stays open or closed the way this browser left it
    function applyRemembered(area){
        area.querySelectorAll('details[data-remember]').forEach(function(el){
            let left = null;
            try { left = localStorage.getItem(el.dataset.remember); } catch(e) {}
            if (left) el.open = left === 'open';
        });
    }
    applyRemembered(document);
    document.addEventListener('toggle', function(ev){
        const key = ev.target.dataset.remember;
        if (key) try { localStorage.setItem(key, ev.target.open ? 'open' : 'closed'); } catch(e) {}
    }, true);

    // The user and the owner-only buttons are filled in before the new content is shown
    document.addEventListener('htmx:before:swap', function(ev){
        ev.detail.tasks.forEach(function(task){ HomeHub.applyUserContext(task.fragment); applyRemembered(task.fragment); });
        // Only the rows and other named parts move during an update; the rest changes at once
        root.dataset.updating = '';
        rememberRow(ev.detail.ctx);
    });
    document.addEventListener('htmx:after:swap', function(ev){
        const ctx = ev.detail.ctx;
        // The results in the search box are not the page
        if (ctx.sourceElement && ctx.sourceElement.closest('#searchBox')) return;
        const failed = showMessages();
        if (!failed && ctx.request.method === 'POST') resetForm(ctx.sourceElement);
        listeners.forEach(function(fn){ fn(); });
        focusNextRow();
    });
    document.addEventListener('htmx:finally:swap', function(){ delete root.dataset.updating; });

    // An "add" form (data-reset) is emptied once its entry was saved, ready for the next one
    function resetForm(form){
        if (!form || !form.matches('form[data-reset]')) return;
        form.reset();
        const first = form.querySelector('[data-first]');
        if (first && window.matchMedia('(pointer: fine)').matches) first.focus();
    }

    // Deleting or finishing a row removes the button that had the focus. Keyboard users carry on at the
    // row that took its place instead of at the top of the page.
    let lastRow = null;
    function rememberRow(ctx){
        const row = ctx.sourceElement && ctx.sourceElement.closest && ctx.sourceElement.closest('.row');
        const list = row && row.parentElement;
        lastRow = list && list.id ? { list: list.id, index: Array.prototype.indexOf.call(list.children, row) } : null;
    }
    function focusNextRow(){
        if (!lastRow || document.activeElement !== document.body) return;
        const list = document.getElementById(lastRow.list);
        const rows = list ? list.children : [];
        const row = rows[Math.min(lastRow.index, rows.length - 1)];
        const next = row && row.querySelector('button:not([hidden]), a[href]');
        if (next) next.focus({ preventScroll: true });
        lastRow = null;
    }

    // Answers that are not a page: the page stays as it is and a message says why. What asks again by itself
    // every few seconds (data-quiet) just tries once more.
    function isQuiet(ctx){ return !!(ctx && ctx.sourceElement && ctx.sourceElement.matches && ctx.sourceElement.matches('[data-quiet]')); }
    document.addEventListener('htmx:response:error', function(ev){
        const ctx = ev.detail.ctx;
        if (isQuiet(ctx)) return;
        const status = ctx.response.status;
        if (status === 404 && ctx.request.method === 'POST'){
            globalToast(t('That is no longer there. The page was updated.'), 'info');
            HomeHub.refresh();
        } else if (status !== 401) {
            globalToast(t('That did not work. Please try again.'), 'error');
        }
    });
    document.addEventListener('htmx:error', function(ev){
        if (isQuiet(ev.detail.ctx)) return;
        // No answer at all, or the page was left while it was on its way
        if (ev.detail.ctx && !ev.detail.ctx.response) globalToast(t('Could not reach the server.'), 'error');
        else console.error(ev.detail.error);
    });
})();
