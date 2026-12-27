// Expenses: the month picker, the total worked out while typing, and choosing several entries at once.
// Everything else is links and forms that htmx sends (docs/design-rules.md).
(function(){
    let picker = null;

    HomeHub.onPage(function(){
        if (picker) picker.destroy();
        const label = document.getElementById('calendar-header');
        const shown = label.dataset.month.split('-').map(Number);
        picker = MonthPicker.attach({
            label: label,
            swipeArea: document.getElementById('calendar-grid'),
            current: function(){ return { year: shown[0], month: shown[1] - 1 }; },
            go: function(year, month){ HomeHub.open('/expenses?y=' + year + '&m=' + (month + 1)); },
        });
        countSelected();
    });

    // Quantity × unit price fills in the amount; a blank quantity means one unit
    document.addEventListener('input', function(ev){
        const form = ev.target.closest('#expenseForm');
        if (!form || (ev.target.name !== 'quantity' && ev.target.name !== 'unit_price')) return;
        const quantity = parseFloat(form.elements.quantity.value || '1');
        const price = parseFloat(form.elements.unit_price.value);
        if (quantity > 0 && price > 0){
            form.elements.amount.value = (quantity * price).toFixed(Number(form.dataset.precision));
            form.elements.amount.dispatchEvent(new Event('input', { bubbles: true }));
        }
    });

    // The filter above the entries is sent as soon as something is chosen, and shortly after typing stops
    let typing = 0;
    document.addEventListener('change', function(ev){
        if (ev.target.matches('#entryFilter select')) ev.target.form.requestSubmit();
    });
    document.addEventListener('input', function(ev){
        if (!ev.target.matches('#entryFilter input[type="search"]')) return;
        const form = ev.target.form;
        clearTimeout(typing);
        typing = setTimeout(function(){ if (form.isConnected) form.requestSubmit(); }, 350);
    });

    // Select several
    function boxes(){ return Array.from(document.querySelectorAll('.row-select:not([hidden])')); }
    function countSelected(){
        const all = document.getElementById('selectAll');
        if (!all) return;
        const ticked = boxes().filter(function(box){ return box.checked; }).length;
        all.checked = ticked > 0 && ticked === boxes().length;
        all.indeterminate = ticked > 0 && !all.checked;
    }
    document.addEventListener('change', function(ev){
        if (ev.target.id === 'selectAll') boxes().forEach(function(box){ box.checked = ev.target.checked; });
        else if (ev.target.classList.contains('row-select')) countSelected();
    });
})();
