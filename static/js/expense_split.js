// "Split with" on the expense forms (_expense_split.html): shows what each person's part comes to, and
// refuses to save a split that does not add up. The form around it has either an amount, or a unit price
// and a default quantity.
(function(){
    function number(input){
        const value = parseFloat(input ? input.value : '');
        return isNaN(value) ? null : value;
    }

    // As grouped() in app/expense_view.py: rupees in lakhs, and no decimals on a whole amount
    function grouped(value, currency, precision){
        const rounded = Number(value.toFixed(precision));
        return rounded.toLocaleString(currency === '₹' ? 'en-IN' : 'en-US', {
            minimumFractionDigits: Number.isInteger(rounded) ? 0 : precision, maximumFractionDigits: precision,
        });
    }

    function refresh(box){
        const form = box.closest('form');
        const precision = Number(box.dataset.precision);
        const money = function(value){ return box.dataset.currency + grouped(value, box.dataset.currency, precision); };
        const amount = form.elements.amount || form.elements.unit_price;
        const quantity = form.elements.amount ? 1 : number(form.elements.default_quantity) || 1;
        const total = number(amount) === null ? null : number(amount) * quantity;
        const mode = form.elements.split_mode.value;
        const uneven = mode !== 'equal';
        let sum = 0;
        const ticked = [];
        box.querySelectorAll('.split-row').forEach(function(row){
            const part = { ticked: row.querySelector('[type=checkbox]'), weight: row.querySelector('[type=number]'), out: row.querySelector('output') };
            part.weight.hidden = !uneven;
            part.weight.disabled = !uneven || !part.ticked.checked;
            part.out.textContent = '';
            if (!part.ticked.checked) return;
            part.value = uneven ? number(part.weight) || 0 : 1;
            sum += part.value;
            ticked.push(part);
        });
        if (mode !== 'amount' && total > 0 && sum > 0) ticked.forEach(function(part){ part.out.textContent = money(total * part.value / sum); });

        const problem = !ticked.length ? '' : problemWith(mode, sum, total, money, precision);
        const hint = box.querySelector('.field-hint');
        hint.textContent = problem || (ticked.length ? '' : t("Nobody ticked: a personal expense that isn't shared."));
        hint.classList.toggle('is-late', !!problem);
        // The browser itself then refuses to submit the form and shows why
        form.elements.split_mode.setCustomValidity(problem);
    }

    function problemWith(mode, sum, total, money, precision){
        if (mode === 'equal') return '';
        if (sum <= 0) return t('Enter a value for at least one person.');
        if (mode === 'percent' && Math.abs(100 - sum) > 0.01){
            const values = { sum: round(sum) + '%', left: round(100 - sum) + '%', over: round(sum - 100) + '%' };
            return sum < 100 ? t('Percentages add up to {sum}: {left} left to assign.', values) : t('Percentages add up to {sum}: {over} too much.', values);
        }
        if (mode === 'amount'){
            if (total === null) return t('Enter the total amount first.');
            if (Math.abs(total - sum) > 0.5 / Math.pow(10, precision)){
                const values = { sum: money(sum), total: money(total), left: money(total - sum), over: money(sum - total) };
                return sum < total ? t('Amounts add up to {sum} of {total}: {left} left to assign.', values) : t('Amounts add up to {sum} of {total}: {over} too much.', values);
            }
        }
        return '';
    }
    function round(value){ return String(Number(value.toFixed(2))); }

    // Another way to split: the old values mean something else, so it starts with even ones
    function startEven(box){
        const form = box.closest('form');
        const mode = form.elements.split_mode.value;
        const digits = mode === 'amount' ? Number(box.dataset.precision) : 2;
        const total = mode === 'percent' ? 100 : number(form.elements.amount);
        const rows = Array.from(box.querySelectorAll('.split-row'));
        rows.forEach(function(row){ row.querySelector('[type=number]').value = ''; });
        const ticked = rows.filter(function(row){ return row.querySelector('[type=checkbox]').checked; });
        const each = Math.floor(total * Math.pow(10, digits) / ticked.length) / Math.pow(10, digits);
        ticked.forEach(function(row, i){
            const last = i === ticked.length - 1;
            if (mode === 'shares') row.querySelector('[type=number]').value = '1';
            else if (total !== null && mode !== 'equal') row.querySelector('[type=number]').value = String(Number((last ? total - each * i : each).toFixed(digits)));
        });
    }

    function changed(ev){
        const form = ev.target.form;
        const box = form && form.querySelector('.split-box');
        if (!box) return;
        const name = ev.target.name;
        if (ev.type === 'change'){
            if (name === 'split_mode') startEven(box);
            // Who pays normally shares the expense too; untick them for "I paid for others"
            if (name === 'payer') box.querySelectorAll('[name=split_with]').forEach(function(tick){
                if (tick.value === ev.target.value && box.querySelector('[name=split_with]:checked')) tick.checked = true;
            });
            if (name === 'split_with'){
                const weight = ev.target.closest('.split-row').querySelector('[type=number]');
                if (!ev.target.checked) weight.value = '';
                else if (form.elements.split_mode.value === 'shares' && !weight.value) weight.value = '1';
            }
        }
        refresh(box);
    }
    document.addEventListener('input', changed);
    document.addEventListener('change', changed);
    HomeHub.onPage(function(){ document.querySelectorAll('.split-box').forEach(refresh); });
})();
