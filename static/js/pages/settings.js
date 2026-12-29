// The setup screen and the settings page: rows that are added and removed, and the colour picker beside a colour field
(function(){
    const context = document.createElement('canvas').getContext('2d');

    // Any CSS colour as #rrggbb, which is all a colour picker understands; null when it is not one
    function asHex(value){
        if (!value || !CSS.supports('color', value)) return null;
        context.fillStyle = '#000000';
        context.fillStyle = value;
        return /^#[0-9a-f]{6}$/.test(context.fillStyle) ? context.fillStyle : null;
    }

    function showColour(field){
        const picker = field.querySelector('[data-colour-picker]');
        const hex = asHex(field.querySelector('input[type="text"]').value.trim());
        picker.value = hex || '#888888';
        picker.classList.toggle('is-unset', !hex);
    }

    function showColours(){ document.querySelectorAll('.colour-input').forEach(showColour); }
    if (window.HomeHub && HomeHub.onPage) HomeHub.onPage(showColours); else showColours();

    // What is wrong is said at the top of its card, which can be far above the Save button that was pressed
    function showProblem(){
        const problem = document.querySelector('.settings-card [role="alert"]');
        if (problem) problem.scrollIntoView({ block: 'nearest' });
    }
    if (window.HomeHub && HomeHub.onPage) HomeHub.onPage(showProblem);

    document.addEventListener('input', function(ev){
        const field = ev.target.closest('.colour-input');
        if (!field) return;
        if (ev.target.matches('[data-colour-picker]')) field.querySelector('input[type="text"]').value = ev.target.value;
        showColour(field);
    });

    // Someone who is saved already goes when the list is saved: that asks first (data-confirm in app.js), and says
    // whom it is about, because the server removes nobody it is not told about
    function askBeforeSaving(row){
        const form = row.closest('form');
        const removed = document.createElement('input');
        removed.type = 'hidden';
        removed.name = 'removed';
        removed.value = row.querySelector('input[type="text"]').value;
        form.appendChild(removed);
        form.dataset.confirm = [form.dataset.confirm, row.dataset.removal].filter(Boolean).join('\n');
    }

    document.addEventListener('click', function(ev){
        const add = ev.target.closest('[data-add-row]');
        if (add){
            const template = document.getElementById(add.dataset.addRow);
            const list = document.getElementById(add.dataset.addRow + 's');
            list.appendChild(template.content.cloneNode(true));
            list.lastElementChild.querySelectorAll('.colour-input').forEach(showColour);
            list.lastElementChild.querySelector('input[type="text"]').focus();
            return;
        }
        const remove = ev.target.closest('[data-remove-row]');
        if (remove){
            const row = remove.closest('.edit-row');
            const near = row.nextElementSibling || row.previousElementSibling;
            if (row.dataset.removal) askBeforeSaving(row);
            row.remove();
            if (near) near.querySelector('input[type="text"]').focus();
        }
    });

    // After a rename the page is loaded again where it was scrolled to, and its address still says who was renamed
    const address = new URL(location.href);
    if (address.searchParams.has('rename') && !document.getElementById('renameForm')){
        address.searchParams.delete('rename');
        history.replaceState(history.state, '', address);
    }

    // Esc leaves a name as it was, like Cancel beside it
    document.addEventListener('keydown', function(ev){
        if (ev.key === 'Escape' && ev.target.id === 'newName') document.querySelector('[data-cancel-rename]').click();
    });

    // Enter in a row adds the next one instead of sending a list that is not finished
    document.addEventListener('keydown', function(ev){
        if (ev.key !== 'Enter' || ev.isComposing || !ev.target.matches('.edit-row > input[type="text"]:not([form])')) return;
        ev.preventDefault();
        const next = ev.target.closest('.edit-row').nextElementSibling;
        if (next) next.querySelector('input[type="text"]').focus();
        else document.querySelector('[data-add-row="' + ev.target.closest('.edit-rows').id.replace(/s$/, '') + '"]').click();
    });
})();
