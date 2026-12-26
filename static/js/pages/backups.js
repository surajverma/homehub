// Backups: what the ticked parts add up to, with a warning when that is a lot
(function(){
    function formatSize(bytes){
        const units = ['B', 'KB', 'MB', 'GB'];
        let i = 0;
        while (bytes >= 1024 && i < units.length - 1){ bytes /= 1024; i++; }
        return (i === 0 ? Math.round(bytes) : bytes.toFixed(1)) + ' ' + units[i];
    }
    function updateTotal(){
        const boxes = Array.from(document.querySelectorAll('.backup-part:checked'));
        const total = boxes.reduce(function(sum, box){ return sum + (Number(box.dataset.bytes) || 0); }, 0);
        const warning = document.getElementById('backupLargeWarning');
        document.getElementById('backupTotal').textContent = formatSize(total);
        warning.hidden = total < Number(warning.dataset.largeBytes);
    }
    document.addEventListener('change', function(ev){ if (ev.target.matches('.backup-part')) updateTotal(); });
    HomeHub.onPage(updateTotal);
})();
