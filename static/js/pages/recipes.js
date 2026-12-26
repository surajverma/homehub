// The recipe form: a text editor in place of each textarea. The textarea is what the form sends.
(function(){
    const form = document.getElementById('recipeForm');
    const error = document.getElementById('recipeFormError');

    const editors = Array.from(form.querySelectorAll('textarea[data-editor]'), function(textarea){
        const host = document.createElement('div');
        textarea.after(host);
        textarea.hidden = true;
        const quill = new Quill(host, {
            theme: 'snow',
            modules: {
                toolbar: [
                    ['bold', 'italic', 'underline'],
                    [{ header: [2, 3, false] }],
                    [{ list: 'ordered' }, { list: 'bullet' }],
                    ['link'],
                    ['clean'],
                ],
                clipboard: { matchVisual: false },  // Better paste from Word
            },
            placeholder: t('Type here...'),
        });
        quill.root.setAttribute('aria-label', form.querySelector('label[for="' + textarea.id + '"]').textContent);
        // Through the editor's own reader, so only what it supports gets in
        quill.setContents(quill.clipboard.convert({ html: textarea.value }), 'silent');
        return { quill: quill, textarea: textarea };
    });

    form.addEventListener('submit', function(ev){
        const empty = editors.every(function(editor){ return !editor.quill.getText().trim(); });
        error.hidden = !empty;
        if (empty){
            ev.preventDefault();
            error.textContent = t('Please add ingredients or instructions (or both).');
            error.scrollIntoView({ block: 'center', behavior: 'smooth' });
            return;
        }
        editors.forEach(function(editor){
            // Real <ul> and <ol> lists. The editor writes every space as &nbsp;, which would never wrap.
            const html = editor.quill.getText().trim() ? editor.quill.getSemanticHTML() : '';
            editor.textarea.value = html.replace(/&nbsp;|\u00a0/g, ' ');
        });
    });
})();
