/*
 * Technical Support portal: small, dependency-free helpers (Phase 25.2).
 *
 *   SP.toast(message, type)     type: success | error | info
 *   data-confirm="Question?"    on a button or link: asks first (data-confirm-title, data-confirm-ok, data-danger)
 *   data-copy="text"            on a button: copies the text
 *   .sp-menu                    profile menu (click to open, Esc / outside click to close)
 *   [data-sp-nav-toggle]        opens and closes the sidebar drawer on small screens
 */
(function () {
    'use strict';

    var SP = window.SP = window.SP || {};

    /* ------------------------------------------------------------ toasts */

    var ICONS = { success: 'fa-circle-check', error: 'fa-circle-exclamation', info: 'fa-circle-info' };

    SP.toast = function (message, type) {
        var host = document.getElementById('sp-toasts');
        if (!host || !message) { return; }
        type = ICONS[type] ? type : 'info';
        var item = document.createElement('div');
        item.className = 'sp-toast is-' + type;
        item.setAttribute('role', type === 'error' ? 'alert' : 'status');
        var icon = document.createElement('i');
        icon.className = 'fa-solid ' + ICONS[type];
        var text = document.createElement('span');
        text.textContent = message;
        item.appendChild(icon);
        item.appendChild(text);
        host.appendChild(item);
        window.setTimeout(function () {
            item.style.opacity = '0';
            item.style.transition = 'opacity .2s';
            window.setTimeout(function () { item.remove(); }, 220);
        }, type === 'error' ? 6000 : 3500);
    };

    /* ------------------------------------------------------------ confirm dialog */

    function ensureDialog() {
        var dialog = document.getElementById('sp-confirm');
        if (dialog) { return dialog; }
        dialog = document.createElement('dialog');
        dialog.id = 'sp-confirm';
        dialog.className = 'sp-dialog';
        dialog.innerHTML =
            '<form method="dialog">' +
            '<div class="sp-dialog-body"><h3></h3><p></p></div>' +
            '<div class="sp-dialog-foot">' +
            '<button class="qt-btn qt-btn--ghost" value="cancel">Cancel</button>' +
            '<button class="qt-btn qt-btn--primary" value="ok"></button>' +
            '</div></form>';
        document.body.appendChild(dialog);
        return dialog;
    }

    document.addEventListener('click', function (event) {
        var trigger = event.target.closest('[data-confirm]');
        if (!trigger) { return; }
        if (trigger.dataset.spConfirmed === '1') {
            delete trigger.dataset.spConfirmed;
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();

        var dialog = ensureDialog();
        dialog.querySelector('h3').textContent = trigger.dataset.confirmTitle || 'Are you sure?';
        dialog.querySelector('p').textContent = trigger.dataset.confirm;
        var ok = dialog.querySelector('button[value="ok"]');
        ok.textContent = trigger.dataset.confirmOk || 'Confirm';
        var isDanger = trigger.hasAttribute('data-danger');
        ok.classList.toggle('qt-btn--danger', isDanger);
        ok.classList.toggle('qt-btn--primary', !isDanger);
        dialog.returnValue = '';
        dialog.onclose = function () {
            if (dialog.returnValue === 'ok') {
                trigger.dataset.spConfirmed = '1';
                trigger.click();
            }
        };
        dialog.showModal();
    }, true);

    /* ------------------------------------------------------------ copy */

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-copy]');
        if (!button) { return; }
        var value = button.dataset.copy;
        var done = function () { SP.toast('Copied', 'success'); };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(value).then(done, function () { SP.toast('Could not copy', 'error'); });
        }
    });

    /* ------------------------------------------------------------ profile menu and drawer */

    function closeMenus(except) {
        document.querySelectorAll('.sp-menu.is-open').forEach(function (menu) {
            if (menu === except) { return; }
            menu.classList.remove('is-open');
            var btn = menu.querySelector('.sp-menu-trigger');
            if (btn) { btn.setAttribute('aria-expanded', 'false'); }
        });
    }

    document.addEventListener('click', function (event) {
        var trigger = event.target.closest('.sp-menu-trigger');
        if (trigger) {
            var menu = trigger.closest('.sp-menu');
            closeMenus(menu);
            var open = menu.classList.toggle('is-open');
            trigger.setAttribute('aria-expanded', open ? 'true' : 'false');
        } else {
            var clickedInsideOpenMenu = false;
            document.querySelectorAll('.sp-menu.is-open').forEach(function (menu) {
                if (menu.contains(event.target)) { clickedInsideOpenMenu = true; }
            });
            if (!clickedInsideOpenMenu) { closeMenus(); }
        }
        if (event.target.closest('[data-sp-nav-toggle]')) {
            var app = document.querySelector('.sp-app');
            if (app) { app.classList.toggle('is-nav-open'); }
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape') { return; }
        closeMenus();
        var app = document.querySelector('.sp-app');
        if (app) { app.classList.remove('is-nav-open'); }
    });

    /* ------------------------------------------------------------ tickets */

    // A select marked data-autosubmit saves its form when changed
    document.addEventListener('change', function (event) {
        var select = event.target.closest('[data-autosubmit]');
        if (select && select.form) { select.form.submit(); }
        var file = event.target.closest('[data-file-input]');
        if (file) {
            var label = file.closest('.sp-composer').querySelector('[data-file-label]');
            if (label) { label.textContent = file.files.length ? file.files[0].name : ''; }
        }
    });

    /* ------------------------------------------------------------ voice messages */

    // Record: the recording becomes the composer's file, sent with Send like any attachment.
    // Needs a secure page (https or localhost) and a browser with MediaRecorder; else the button stays hidden.
    var RECORD_TYPES = [['audio/webm;codecs=opus', '.webm'], ['audio/ogg;codecs=opus', '.ogg'], ['audio/mp4', '.m4a'], ['audio/webm', '.webm']];
    var MAX_RECORD_S = 300;
    var recorder = null, recordTimer = null, recordStart = 0;

    function canRecord() {
        return !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia &&
                  window.MediaRecorder && window.DataTransfer);
    }

    function showRecordButton() {
        if (!canRecord()) { return; }
        document.querySelectorAll('[data-record]').forEach(function (button) { button.hidden = false; });
    }

    function clock(seconds) {
        return Math.floor(seconds / 60) + ':' + ('0' + (seconds % 60)).slice(-2);
    }

    function recordUi(button, on, seconds) {
        button.classList.toggle('is-recording', on);
        button.setAttribute('aria-pressed', on ? 'true' : 'false');
        var label = button.querySelector('[data-record-label]');
        if (label) { label.textContent = on ? 'Stop ' + clock(seconds || 0) : 'Record'; }
    }

    function stopRecording() {
        if (recorder && recorder.state !== 'inactive') { recorder.stop(); }
    }

    function startRecording(button) {
        var composer = button.closest('.sp-composer');
        var input = composer && composer.querySelector('[data-file-input]');
        if (!input) { return; }
        navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
            var choice = RECORD_TYPES.filter(function (t) { return MediaRecorder.isTypeSupported(t[0]); })[0];
            var chunks = [];
            recorder = choice ? new MediaRecorder(stream, { mimeType: choice[0] }) : new MediaRecorder(stream);
            recorder.ondataavailable = function (event) { if (event.data && event.data.size) { chunks.push(event.data); } };
            recorder.onstop = function () {
                window.clearInterval(recordTimer);
                stream.getTracks().forEach(function (track) { track.stop(); });
                var seconds = Math.round((Date.now() - recordStart) / 1000);
                recorder = null;
                recordUi(button, false);
                if (!chunks.length || !document.body.contains(input)) { return; }
                var type = (chunks[0].type || (choice && choice[0]) || 'audio/webm').split(';')[0];
                var extension = (RECORD_TYPES.filter(function (t) { return t[0].split(';')[0] === type; })[0] || [0, '.webm'])[1];
                var file = new File(chunks, 'voice-message-' + Date.now() + extension, { type: type });
                var list = new DataTransfer();
                list.items.add(file);
                input.files = list.files;
                var label = composer.querySelector('[data-file-label]');
                if (label) { label.textContent = 'Voice message ' + clock(seconds) + ' · press Send'; }
            };
            recordStart = Date.now();
            recorder.start();
            recordUi(button, true, 0);
            recordTimer = window.setInterval(function () {
                var seconds = Math.round((Date.now() - recordStart) / 1000);
                recordUi(button, true, seconds);
                if (seconds >= MAX_RECORD_S) { stopRecording(); }
            }, 500);
        }).catch(function () {
            SP.toast('Allow microphone access in the browser to record a voice message.', 'error');
        });
    }

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-record]');
        if (!button) { return; }
        if (recorder) { stopRecording(); } else { startRecording(button); }
    });

    // Sending while still recording: finish the recording first, then send
    document.addEventListener('submit', function (event) {
        if (!recorder || !event.target.classList || !event.target.classList.contains('sp-composer')) { return; }
        event.preventDefault();
        event.stopImmediatePropagation();
        var form = event.target;
        var done = recorder.onstop;
        recorder.onstop = function () { done(); window.setTimeout(function () { form.requestSubmit(); }, 0); };
        stopRecording();
    }, true);

    function scrollThread() {
        var thread = document.querySelector('#sp-thread .sp-thread');
        if (thread) { thread.scrollTop = thread.scrollHeight; }
    }
    document.addEventListener('DOMContentLoaded', function () { scrollThread(); showRecordButton(); });
    document.body.addEventListener('htmx:beforeSwap', function (event) {
        if (event.target && event.target.id === 'sp-thread') { stopRecording(); }
    });
    document.body.addEventListener('htmx:afterSwap', function (event) {
        if (event.target && event.target.id === 'sp-thread') {
            showRecordButton();
            scrollThread();
            var body = document.getElementById('sp-body');
            if (body && !event.target.querySelector('.sp-alert')) { body.focus(); }
        }
    });

    /* ------------------------------------------------------------ calls (Phase 29) */

    // Call: record the intent on the server first, then dial. Back on the page, show the outcome form.
    var callPending = false;
    document.addEventListener('click', function (event) {
        var link = event.target.closest('[data-sp-call]');
        if (!link) { return; }
        event.preventDefault();
        fetch(link.getAttribute('data-sp-call'), { method: 'POST', credentials: 'same-origin' }).then(function (response) {
            return response.json().then(function (body) { return { ok: response.ok, body: body }; });
        }).then(function (result) {
            if (!result.ok) {
                SP.toast((result.body.error && result.body.error.message) || 'The call could not be started.', 'error');
                return;
            }
            callPending = true;
            window.location.href = result.body.data.tel;
            // On a computer without a phone app nothing leaves the page: show the form after a moment
            window.setTimeout(function () { if (!document.hidden && callPending) { callPending = false; window.location.reload(); } }, 4000);
        }).catch(function () { SP.toast('You appear to be offline.', 'error'); });
    });
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden && callPending) {
            callPending = false;
            window.location.reload();
        }
    });

    /* ------------------------------------------------------------ htmx feedback */

    document.body.addEventListener('htmx:responseError', function (event) {
        var message = 'Something went wrong. Please try again.';
        try {
            var body = JSON.parse(event.detail.xhr.responseText);
            message = (body.error && body.error.message) || body.message || message;
        } catch (ignore) { /* not JSON: keep the generic text */ }
        SP.toast(message, 'error');
    });

    document.body.addEventListener('htmx:sendError', function () {
        SP.toast('You appear to be offline.', 'error');
    });

    // A server response can ask for a toast: HX-Trigger: {"sp-toast": {"message": "...", "type": "success"}}
    document.body.addEventListener('sp-toast', function (event) {
        var detail = event.detail || {};
        SP.toast(detail.message || detail.value, detail.type);
    });

    /* ------------------------------------------------------------ theme switch */

    var THEME_KEY = 'qt-theme';

    function getTheme() {
        var current = document.documentElement.getAttribute('data-theme');
        if (current === 'dark' || current === 'light') { return current; }
        try { return window.localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light'; } catch (e) { return 'light'; }
    }

    function syncThemeButton(mode) {
        var btn = document.getElementById('sp-theme-toggle-btn');
        var label = document.getElementById('sp-theme-toggle-label');
        var isDark = mode === 'dark';
        var nextTitle = isDark ? 'Switch to light theme' : 'Switch to dark theme';
        if (btn) {
            btn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
            btn.setAttribute('aria-label', nextTitle);
            btn.setAttribute('title', nextTitle);
        }
        if (label) { label.textContent = isDark ? 'Light' : 'Dark'; }
        var meta = document.getElementById('sp-theme-color');
        if (meta) { meta.setAttribute('content', isDark ? '#111317' : '#4f6ef7'); }
    }

    function setTheme(mode, persist) {
        var next = mode === 'dark' ? 'dark' : 'light';
        document.documentElement.setAttribute('data-theme', next);
        if (persist !== false) {
            try { window.localStorage.setItem(THEME_KEY, next); } catch (e) { /* private mode */ }
        }
        syncThemeButton(next);
        window.dispatchEvent(new CustomEvent('sp:themechange', { detail: { theme: next } }));
        return next;
    }

    window.spTheme = {
        get: getTheme,
        set: setTheme,
        toggle: function () { return setTheme(getTheme() === 'dark' ? 'light' : 'dark', true); },
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { syncThemeButton(getTheme()); });
    } else {
        syncThemeButton(getTheme());
    }
})();
