// Suggestions under a text input.
//   HomeHub.suggest(input, { options, onPick, onRemove, removeLabel })
//     options(query)  returns the texts to offer, best first
//     onPick(text)    a suggestion was chosen (default: put it in the input)
//     onRemove(text)  when given, each suggestion gets a small cross that calls it
// It opens on a click, while typing and with the arrow keys. Arrow keys, Enter and Escape work as in a native list.
(function(){
    let count = 0;

    HomeHub.suggest = function(input, options){
        const box = document.createElement('ul');
        box.className = 'suggest';
        box.id = 'suggest' + (++count);
        box.setAttribute('role', 'listbox');
        box.hidden = true;
        input.after(box);
        input.setAttribute('role', 'combobox');
        input.setAttribute('aria-autocomplete', 'list');
        input.setAttribute('aria-controls', box.id);
        input.setAttribute('aria-expanded', 'false');
        input.setAttribute('autocomplete', 'off');
        let active = -1;

        function close(){
            box.hidden = true;
            active = -1;
            input.setAttribute('aria-expanded', 'false');
            input.removeAttribute('aria-activedescendant');
        }

        function pick(text){
            if (options.onPick) options.onPick(text); else input.value = text;
            close();
            input.focus();
        }

        function mark(index){
            active = index;
            Array.from(box.children).forEach(function(row, i){ row.setAttribute('aria-selected', i === index ? 'true' : 'false'); });
            const row = box.children[index];
            if (!row){ input.removeAttribute('aria-activedescendant'); return; }
            input.setAttribute('aria-activedescendant', row.id);
            row.scrollIntoView({ block: 'nearest' });
        }

        function open(){
            const texts = options.options(input.value.trim().toLowerCase()).slice(0, 50);
            box.replaceChildren(...texts.map(function(text, i){
                const row = document.createElement('li');
                row.id = box.id + '-' + i;
                row.setAttribute('role', 'option');
                const label = document.createElement('span');
                label.textContent = text;
                row.appendChild(label);
                // Choose before the input loses the focus
                row.addEventListener('mousedown', function(ev){ ev.preventDefault(); });
                row.addEventListener('click', function(){ pick(text); });
                if (options.onRemove){
                    const remove = document.createElement('button');
                    remove.type = 'button';
                    remove.tabIndex = -1;
                    remove.title = options.removeLabel(text);
                    remove.setAttribute('aria-label', remove.title);
                    remove.innerHTML = '<i class="fa-solid fa-xmark" aria-hidden="true"></i>';
                    remove.addEventListener('click', function(ev){ ev.stopPropagation(); options.onRemove(text); open(); });
                    row.appendChild(remove);
                }
                return row;
            }));
            if (!texts.length){ close(); return; }
            box.hidden = false;
            input.setAttribute('aria-expanded', 'true');
            mark(-1);
        }

        // Not on focus: the input gets the focus back after each entry, and the list would cover that entry
        input.addEventListener('click', open);
        input.addEventListener('input', open);
        if (input.form) input.form.addEventListener('reset', close);
        input.addEventListener('blur', close);
        input.addEventListener('keydown', function(ev){
            if (ev.isComposing) return;
            if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp'){
                if (box.hidden) open();
                const rows = box.children.length;
                if (!rows) return;
                ev.preventDefault();
                mark(ev.key === 'ArrowDown' ? (active + 1) % rows : (active <= 0 ? rows : active) - 1);
            } else if (ev.key === 'Enter' && active >= 0 && !box.hidden){
                ev.preventDefault();
                ev.stopImmediatePropagation();
                pick(box.children[active].firstChild.textContent);
            } else if (ev.key === 'Escape' && !box.hidden){
                ev.stopPropagation();
                close();
            }
        });
        return { close: close };
    };
})();
