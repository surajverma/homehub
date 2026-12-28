// The search box over the page that is open: the Search links and Ctrl+K (Cmd+K) open it, and htmx fills in
// the results while someone types. On the search page itself they go to its own field.
(function(){
    const box = document.getElementById('searchBox');
    const field = box ? box.querySelector('input') : document.querySelector('#searchForm input');
    if (!field) return;
    const results = document.getElementById('searchBoxResults');

    if (/Mac|iPhone|iPad/.test(navigator.platform)) document.querySelectorAll('.nav-key').forEach(function(key){ key.textContent = '⌘ + K'; });

    function open(){
        if (box && !box.open){
            box.showModal();
            // What was looked for last is still there: brought up to date, and replaced by typing
            htmx.trigger(field, 'refresh');
        }
        field.focus();
        field.select();
    }

    // Another tab or window is a choice too, so only a plain click opens the box
    function isPlain(ev){ return ev.button === 0 && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey && !ev.altKey; }
    document.addEventListener('click', function(ev){
        if (!ev.target.closest('a[data-search]') || !isPlain(ev)) return;
        ev.preventDefault();
        open();
    });
    document.addEventListener('keydown', function(ev){
        if (ev.key.toLowerCase() !== 'k' || !(ev.ctrlKey || ev.metaKey) || ev.shiftKey || ev.altKey || ev.defaultPrevented) return;
        ev.preventDefault();
        // Not over a question that waits for an answer
        if (!document.querySelector('dialog[open]:not(#searchBox), #adminPasswordModal.flex, #userSelectModal.flex')) open();
    });
    if (!box) return;

    document.getElementById('closeSearch').addEventListener('click', function(){ box.close(); });
    box.addEventListener('pointerdown', function(ev){ if (ev.target === box) box.close(); });

    box.addEventListener('keydown', function(ev){
        if (ev.key === 'Escape'){
            // In a search field, Esc would only empty it
            ev.preventDefault();
            box.close();
        }
        if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
        ev.preventDefault();
        const stops = [field, ...results.querySelectorAll('a.row, .search-all')];
        const next = stops.indexOf(document.activeElement) + (ev.key === 'ArrowDown' ? 1 : -1);
        if (stops[next]) stops[next].focus();
    });

    results.addEventListener('click', function(ev){
        const link = ev.target.closest('a');
        if (!link || link.target || !isPlain(ev)) return;
        box.close();
        // A row on this very page: the browser only scrolls to it, unless it was added after the page was opened
        const here = link.pathname + link.search === location.pathname + location.search;
        if (here && link.hash && !document.getElementById(link.hash.slice(1))){
            ev.preventDefault();
            history.replaceState(history.state, '', link.href);
            location.reload();
        }
    });
})();
