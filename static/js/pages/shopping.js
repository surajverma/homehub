// Shopping list: suggests what the household buys often while an item is typed.
// Adding, ticking, editing and deleting are plain forms that htmx sends (docs/design-rules.md).
(function(){
    const HIDDEN = 'shopping:hidden_suggestions';

    function hidden(){
        try { return JSON.parse(localStorage.getItem(HIDDEN)) || []; } catch(e) { return []; }
    }

    HomeHub.suggest(document.getElementById('itemInput'), {
        options: function(query){
            const gone = hidden();
            // Read each time: the list changes as items are added and bought
            return HomeHub.readJson('shoppingSuggestions', []).filter(function(item){
                return !gone.includes(item) && item.toLowerCase().includes(query);
            });
        },
        removeLabel: function(item){ return t('Delete suggestion {item}', { item: item }); },
        onRemove: function(item){
            try { localStorage.setItem(HIDDEN, JSON.stringify(hidden().concat(item))); } catch(e) {}
            // The server also forgets one purchase of it; the suggestion is hidden here either way
            fetch('/api/shopping/history', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ item: item }),
            }).catch(function(){});
        },
    });
})();
