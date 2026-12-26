// Tag fields (the tag_field macro in templates/_ui.html): type a tag and press Enter or a comma, or
// pick one that is already in use. The form sends the tags as a JSON list in "tags".
(function(){
    const ready = new WeakSet();

    // The colour of a tag, as tag_hue in app/pages.py
    function tagHue(text){
        let total = 0;
        for (let i = 0; i < text.length; i++) total = (total * 31 + text.charCodeAt(i)) | 0;
        return Math.abs(total) % 360;
    }

    function start(field){
        if (ready.has(field)) return;
        ready.add(field);
        const input = field.querySelector('input');
        const first = JSON.parse(field.dataset.tags || '[]');
        const hidden = document.createElement('input');
        hidden.type = 'hidden';
        hidden.name = input.name;
        input.removeAttribute('name');
        // Reset puts an input back to its first value: empty, now that the tags are pills
        input.defaultValue = input.value = '';
        field.appendChild(hidden);
        let tags = [];

        function show(list){
            tags = list;
            hidden.value = JSON.stringify(tags);
            field.querySelectorAll('.tag').forEach(function(pill){ pill.remove(); });
            tags.forEach(function(tag){
                const pill = document.createElement('span');
                pill.className = 'tag';
                pill.style.setProperty('--tag-hue', tagHue(tag));
                pill.textContent = tag;
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.setAttribute('aria-label', t('Remove tag {tag}', { tag: tag }));
                remove.innerHTML = '<i class="fa-solid fa-xmark" aria-hidden="true"></i>';
                remove.addEventListener('click', function(){
                    show(tags.filter(function(other){ return other !== tag; }));
                    input.focus();
                });
                pill.appendChild(remove);
                field.insertBefore(pill, input);
            });
        }

        function add(text){
            const added = text.split(',').map(function(tag){ return tag.trim(); }).filter(Boolean);
            input.value = '';
            if (added.length) show(Array.from(new Set(tags.concat(added))));
        }

        show(first);
        HomeHub.suggest(input, {
            options: function(query){
                // Read each time: the list grows as tags are added (#knownTags, from the known_tags macro)
                return HomeHub.readJson('knownTags', []).filter(function(tag){ return !tags.includes(tag) && tag.toLowerCase().includes(query); });
            },
            onPick: add,
        });
        input.addEventListener('keydown', function(ev){
            if (ev.isComposing) return;
            if ((ev.key === 'Enter' && input.value.trim()) || ev.key === ','){
                ev.preventDefault();
                add(input.value);
            } else if (ev.key === 'Backspace' && !input.value && tags.length){
                show(tags.slice(0, -1));
            }
        });
        field.addEventListener('click', function(ev){ if (ev.target === field) input.focus(); });
        // A tag typed but not yet confirmed still counts. Capture phase: before htmx reads the form.
        const form = input.form;
        if (form){
            form.addEventListener('submit', function(){ add(input.value); }, true);
            form.addEventListener('reset', function(){ show(first); });
        }
    }

    HomeHub.onPage(function(){ document.querySelectorAll('.tag-field').forEach(start); });
})();
