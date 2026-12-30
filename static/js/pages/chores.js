// Chores: suggests chores that were added before in this browser while one is typed.
// Everything else on the page is plain forms that htmx sends (docs/design-rules.md).
(function(){
    const HIDDEN = 'chores:hidden_suggestions';
    const HISTORY = 'chores:history_suggestions';
    const input = document.getElementById('choreInput');

    function read(key){
        try { return JSON.parse(localStorage.getItem(key)) || []; } catch(e) { return []; }
    }
    function remember(key, text){
        try { localStorage.setItem(key, JSON.stringify(Array.from(new Set(read(key).concat(text))))); } catch(e) {}
    }

    HomeHub.suggest(input, {
        options: function(query){
            const skip = read(HIDDEN).concat(Array.from(document.querySelectorAll('#openChores .row-title'), function(title){
                return title.textContent.trim();
            }));
            return read(HISTORY).filter(function(text){ return !skip.includes(text) && text.toLowerCase().includes(query); });
        },
        removeLabel: function(text){ return t('Hide suggestion {item}', { item: text }); },
        onRemove: function(text){ remember(HIDDEN, text); },
    });
    input.form.addEventListener('submit', function(){
        const text = input.value.trim();
        if (text) remember(HISTORY, text);
    });
})();
