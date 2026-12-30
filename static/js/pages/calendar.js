// Calendar: the month picker, swiping between months, and dragging a reminder to another day.
// Everything else is links and forms that htmx sends (docs/design-rules.md).
(function(){
    let picker = null;

    HomeHub.onPage(function(){
        if (picker) picker.destroy();
        const label = document.getElementById('calLabel');
        const shown = label.dataset.month.split('-').map(Number);
        picker = MonthPicker.attach({
            label: label,
            swipeArea: document.getElementById('calendar'),
            current: function(){ return { year: shown[0], month: shown[1] - 1 }; },
            go: function(year, month){
                const url = new URL(document.getElementById('calToday').href);
                url.searchParams.set('month', year + '-' + String(month + 1).padStart(2, '0') + '-01');
                HomeHub.open(url.pathname + url.search);
            },
            today: function(){ document.getElementById('calToday').click(); },
        });
        document.querySelectorAll('[data-drag]').forEach(function(item){
            item.draggable = HomeHub.mayChange(item.dataset.dragOwner);
        });
    });

    // Turning "Repeats" off removes the recurring reminder, so the question before saving says that
    document.addEventListener('change', function(ev){
        const form = ev.target.form;
        if (ev.target.name !== 'repeats' || !form.dataset.confirmSingle) return;
        form.dataset.confirmRule = form.dataset.confirmRule || form.dataset.confirm;
        form.dataset.confirm = ev.target.checked ? form.dataset.confirmRule : form.dataset.confirmSingle;
    });

    // Drag and drop
    let dragged = null;
    function dayUnder(ev){ return dragged && ev.target.closest && ev.target.closest('.month-day'); }
    function mark(day){
        document.querySelectorAll('.month-day.is-drop').forEach(function(el){ if (el !== day) el.classList.remove('is-drop'); });
        if (day) day.classList.add('is-drop');
    }
    document.addEventListener('dragstart', function(ev){
        const item = ev.target.closest && ev.target.closest('[data-drag]');
        if (!item || !item.draggable) return;
        dragged = item.dataset.drag;
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', item.textContent.trim());
    });
    document.addEventListener('dragover', function(ev){
        const day = dayUnder(ev);
        mark(day);
        if (day) ev.preventDefault();
    });
    document.addEventListener('drop', function(ev){
        const day = dayUnder(ev);
        if (!day) return;
        ev.preventDefault();
        const form = document.getElementById('moveReminder');
        form.action = '/calendar/move/' + dragged;
        form.elements.date.value = day.dataset.date;
        form.requestSubmit();
    });
    document.addEventListener('dragend', function(){ dragged = null; mark(null); });
})();
