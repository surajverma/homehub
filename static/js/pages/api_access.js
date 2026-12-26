// API access: presets, and the rules between the access table and the two options below it
(function(){
    const NEEDS_ACT_AS = ['presence', 'statuses'];
    // Allow deleting moves items to the trash, so it needs Read & write on a tool that has one
    const DELETABLE = ['reminders', 'shopping', 'chores', 'notes', 'recipes', 'expiry', 'expenses'];
    const form = function(){ return document.getElementById('createTokenForm'); };
    const actAs = function(){ return document.getElementById('actAs'); };

    function levelOf(tool){
        const checked = form().querySelector('input[name="perm_' + tool + '"]:checked');
        return checked ? checked.value : 'none';
    }
    function setLevel(tool, level){
        const radio = form().querySelector('input[name="perm_' + tool + '"][value="' + level + '"]');
        if (radio) radio.checked = true;
    }
    function syncDelete(){
        const box = document.getElementById('allowDelete');
        const possible = DELETABLE.some(function(tool){ return levelOf(tool) === 'write'; });
        box.disabled = !possible;
        if (!possible) box.checked = false;
        box.closest('label').classList.toggle('opacity-60', !possible);
    }
    function showPreset(chosen){
        document.querySelectorAll('#presetButtons [data-preset]').forEach(function(button){
            button.setAttribute('aria-pressed', button === chosen ? 'true' : 'false');
        });
    }

    document.addEventListener('click', function(ev){
        const button = ev.target.closest('#presetButtons [data-preset]');
        if (!button) return;
        const preset = JSON.parse(button.parentElement.dataset.presets)[button.dataset.preset];
        form().querySelectorAll('.tool-row').forEach(function(row){
            setLevel(row.dataset.tool, preset.permissions[row.dataset.tool] || 'none');
        });
        actAs().checked = preset.act_as;
        document.getElementById('actAsAuto').hidden = true;
        syncDelete();
        showPreset(button);
    });

    document.addEventListener('change', function(ev){
        const target = ev.target;
        if (!target.closest('#createTokenForm') || target.id === 'tokenName') return;
        const note = document.getElementById('actAsAuto');
        if (target.matches('.tool-level')){
            // Setting who is home or a person's status is always for a family member
            const tool = target.name.replace('perm_', '');
            if (NEEDS_ACT_AS.includes(tool) && target.value === 'write' && !actAs().checked){
                actAs().checked = true;
                note.hidden = false;
            }
        } else if (target === actAs()){
            note.hidden = true;
            if (!target.checked) NEEDS_ACT_AS.forEach(function(tool){ if (levelOf(tool) === 'write') setLevel(tool, 'read'); });
        }
        syncDelete();
        showPreset(null);
    });

    HomeHub.onPage(function(){ if (form()) syncDelete(); });

    // The answer to a form without htmx: a reload must open the page again instead of sending the form twice
    if (location.pathname !== '/admin/api') history.replaceState(null, '', '/admin/api?user=' + encodeURIComponent(HomeHub.currentUser()));
})();
