// Recurring expenses: before a change or a delete is sent, the server says what it would do to the entries
// that already exist, and that is asked first. Everything else is plain forms that htmx sends.
(function(){
    // The date a change starts from stays between the start and the end that are typed in
    document.addEventListener('change', function(ev){
        const form = ev.target.form;
        const from = form && form.elements.effective_from;
        if (!from || (ev.target.name !== 'start_date' && ev.target.name !== 'end_date')) return;
        from.min = form.elements.start_date.value;
        from.max = form.elements.end_date.value;
        if (from.min && from.value < from.min) from.value = from.min;
        if (from.max && from.value > from.max) from.value = from.max;
    });

    function question(form, preview){
        if (preview.title) return { title: preview.title, confirmText: preview.confirm };
        if (!form.elements.edit_strategy) return { title: t('Delete this recurring expense?'), confirmText: t('Delete'), danger: true };
        const everything = preview.strategy === 'rewrite_all';
        return {
            title: everything ? t('Change every entry, past ones included?')
                : preview.strategy === 'split_rule' ? t('End this one and start a new one?')
                : preview.past || preview.hand_edited ? t('Change entries that already exist?') : t('Save changes to this recurring expense?'),
            confirmText: t('Save changes'),
            danger: everything || preview.removed > 0 || preview.hand_edited > 0,
        };
    }

    // Capture phase, so this runs before htmx sends the form
    document.addEventListener('submit', async function(ev){
        const form = ev.target;
        if (!form.dataset.preview || form._confirmed) return;
        ev.preventDefault();
        ev.stopImmediatePropagation();
        let preview;
        try {
            preview = await (await fetch(form.dataset.preview, { method: 'POST', body: new FormData(form) })).json();
        } catch(e) {
            globalToast(t('Could not reach the server.'), 'error');
            return;
        }
        if (!preview.ok){ globalToast(preview.error, 'error'); return; }
        const ok = await confirmDialog(Object.assign({ message: preview.summary, details: preview.details }, question(form, preview)));
        if (!ok || !form.isConnected) return;
        form._confirmed = true;
        form.requestSubmit();
        form._confirmed = false;
    }, true);
})();
