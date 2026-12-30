// Home: the greeting, the status of the person using this browser, and keeping an open page up to date.
(function(){
    const REFRESH_MS = 5 * 60 * 1000;
    let updated = Date.now();

    function greet(){
        const hour = new Date().getHours();
        const name = HomeHub.currentUser();
        document.getElementById('greeting').textContent = !name ? document.title
            : hour < 12 ? t('Good morning, {name}', { name: name })
            : hour < 17 ? t('Good afternoon, {name}', { name: name })
            : t('Good evening, {name}', { name: name });
        // The same calendar as the rest of HomeHub: on its own, Thai would show the Buddhist year (2569 for 2026)
        document.getElementById('today').textContent = new Date().toLocaleDateString(window.I18N.locale, { dateStyle: 'full', calendar: 'gregory' });
    }

    // Who is home: the buttons are for family members only, and show the status that is set
    function showMyStatus(){
        const box = document.getElementById('myStatus');
        if (!box) return;
        const user = HomeHub.currentUser();
        const people = HomeHub.readJson('familyData', []);
        box.hidden = !people.includes(user);
        const row = Array.from(document.querySelectorAll('#whoIsHome [data-member]')).find(function(li){ return li.dataset.member === user; });
        box.querySelectorAll('button[name="status"]').forEach(function(button){
            button.setAttribute('aria-pressed', row && row.dataset.status === button.value ? 'true' : 'false');
        });
        allowSave();
    }
    // There is something to save once more than spaces is typed
    function allowSave(){
        const form = document.getElementById('myStatusForm');
        if (form) form.querySelector('button').disabled = !form.elements.text.value.trim();
    }
    document.addEventListener('input', function(ev){ if (ev.target.id === 'myStatusText') allowSave(); });
    // htmx switches the button off while it saves, and on again right after this event
    document.addEventListener('htmx:finally:request', function(){ queueMicrotask(allowSave); });

    greet();
    HomeHub.onPage(function(){ updated = Date.now(); showMyStatus(); });
    document.addEventListener('user-switched', function(){
        greet();
        showMyStatus();
        // "Mine" was somebody else's
        const mine = document.querySelector('#upNext button[aria-current]');
        if (mine) mine.click();
    });

    // Home is often left open on a wall tablet: bring it up to date now and then, but not while someone types
    function keepCurrent(){
        greet();
        const busy = document.getElementById('quickAdd')
            || (document.activeElement && document.activeElement.matches('input, textarea, select'));
        if (!document.hidden && !busy && Date.now() - updated >= REFRESH_MS) HomeHub.refresh();
    }
    setInterval(keepCurrent, 60 * 1000);
    document.addEventListener('visibilitychange', keepCurrent);

    // The weather panel closes like a menu
    const weather = document.getElementById('weather');
    if (weather){
        document.addEventListener('pointerdown', function(ev){ if (!weather.contains(ev.target)) weather.open = false; });
        document.addEventListener('keydown', function(ev){
            if (ev.key !== 'Escape' || !weather.open) return;
            weather.open = false;
            weather.querySelector('summary').focus();
        });
    }
})();
