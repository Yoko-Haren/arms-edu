/*
 * Live notifications, shared by every portal's bell (shared/js/portal-bell.js and heads/js/head-live.js).
 *
 * - ArmsNotify.toggle(n): a "mark read / mark unread" button for one notification in the bell's list.
 * - ArmsNotify.bind(list, toggleUrl, refresh): makes those buttons work (POST /notifications/<id>/toggle/).
 * - ArmsNotify.seen(notifications): the bells call this after every check. The first call only remembers what is
 *   there; after that, each new unread notification pops up in a toast at the corner of the page, without a reload.
 * The bells check every 15 seconds while the tab is visible, and at once when the person comes back to the tab.
 */
(function () {
    'use strict';
    var known = null, stack = null;

    function esc(s) {
        return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function csrf() {          // the token the bell carries (data-csrf), else the cookie
        var el = document.querySelector('[data-csrf]');
        if (el && el.dataset.csrf) return el.dataset.csrf;
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function toggle(n) {
        if (!n || n.id == null) return '';
        var label = n.unread ? 'Mark as read' : 'Mark as unread';
        return '<button type="button" class="live-mark" data-note-toggle="' + esc(n.id) + '" title="' + label + '" aria-label="' +
            label + ': ' + esc(n.title) + '"><i class="fi ' + (n.unread ? 'fi-rr-envelope-open' : 'fi-rr-envelope') + '"></i></button>';
    }

    function bind(list, toggleUrl, refresh) {
        if (!list || !toggleUrl || list.dataset.noteBound) return;
        list.dataset.noteBound = '1';
        list.addEventListener('click', function (e) {
            var b = e.target.closest('[data-note-toggle]');
            if (!b) return;
            e.preventDefault();
            e.stopPropagation();
            b.disabled = true;
            fetch(toggleUrl.replace(/0\/toggle\/$/, b.dataset.noteToggle + '/toggle/'), {
                method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' }
            }).then(function () { if (refresh) refresh(); });
        });
    }

    function toast(n) {
        if (!stack) {
            stack = document.createElement('div');
            stack.className = 'note-toasts';
            stack.setAttribute('role', 'status');
            stack.setAttribute('aria-live', 'polite');
            document.body.appendChild(stack);
        }
        var el = document.createElement(n.url ? 'a' : 'div');
        el.className = 'note-toast';
        if (n.url) el.href = n.url;
        el.innerHTML = '<span class="note-toast-ico"><i class="fi ' + esc(n.icon || 'fi-rr-bell') + '"></i></span>' +
            '<span class="note-toast-text"><b>' + esc(n.title) + '</b><span>' + esc(n.message) + '</span></span>' +
            '<button type="button" class="note-toast-x" aria-label="Dismiss"><i class="fi fi-rr-cross-small"></i></button>';
        el.querySelector('.note-toast-x').addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); el.remove(); });
        stack.appendChild(el);
        while (stack.children.length > 3) stack.firstChild.remove();
        setTimeout(function () { el.classList.add('leaving'); setTimeout(function () { el.remove(); }, 400); }, 9000);
    }

    function seen(notifications) {
        var ids = {};
        (notifications || []).forEach(function (n) { ids[n.id] = true; });
        if (known === null) { known = ids; return; }            // the first check: what was already there
        (notifications || []).slice().reverse().forEach(function (n) {
            if (n.unread && !known[n.id]) toast(n);
        });
        Object.keys(ids).forEach(function (id) { known[id] = true; });
    }

    window.ArmsNotify = { toggle: toggle, bind: bind, seen: seen, INTERVAL: 15000 };
})();
