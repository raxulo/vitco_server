/*
 * Quickyee Theme (qt-) helpers, loaded once in partials/head.html.
 *
 * On/off dropdowns: inside a .qt-page, a <select> whose options are an on/off
 * pair (Enabled / Disabled, Allowed / Locked, Active / Inactive, Yes / No)
 * gets data-qt-toggle and data-state="on" | "off" for the chosen option, kept
 * in step on change. theme.css colors them, so an admin can see at a glance
 * which setting is on and which is off. Option values differ between forms
 * (true/false, 1/0), so the option text decides, not the value.
 */
(() => {
    const ON = new Set(["enabled", "allowed", "active", "yes", "on"]);
    const OFF = new Set(["disabled", "locked", "inactive", "no", "off"]);

    const word = (option) => option.textContent.trim().toLowerCase();

    const isToggle = (select) => {
        const words = Array.from(select.options, word).filter(Boolean);
        return words.length >= 2
            && words.some((w) => ON.has(w))
            && words.some((w) => OFF.has(w))
            && words.every((w) => ON.has(w) || OFF.has(w));
    };

    // The state also goes on the permission box / icon wrapper around the
    // select, so CSS does not depend on :has() being re-evaluated on change.
    const paint = (select) => {
        const chosen = select.options[select.selectedIndex];
        const state = chosen && ON.has(word(chosen)) ? "on" : "off";
        select.dataset.state = state;
        const holder = select.closest(".permission-item, .input-wrapper");
        if (holder) holder.dataset.qtState = state;
    };

    const scan = (root) => {
        root.querySelectorAll(".qt-page select:not([data-qt-toggle])").forEach((select) => {
            if (!isToggle(select)) return;
            select.dataset.qtToggle = "";
            paint(select);
            select.addEventListener("change", () => paint(select));
        });
    };

    document.addEventListener("DOMContentLoaded", () => scan(document));
    // Content swapped in by HTMX
    document.addEventListener("htmx:afterSwap", (event) => scan(event.target));
    // form.reset() restores options without a change event
    document.addEventListener("reset", (event) => {
        setTimeout(() => event.target.querySelectorAll("select[data-qt-toggle]").forEach(paint));
    }, true);
})();

/*
 * Form section menu: <nav data-qt-form-nav> inside a .qt-form-layout lists the
 * form's sections (.settings-card), each with its header icon, title and
 * color. Clicking a link scrolls to the section; while scrolling, the section
 * in view is highlighted. Sections hidden by the page's own scripts (e.g. the
 * fixed-rate section for a non fixed-rate MCC) are hidden in the menu too.
 * The menu is rebuilt when HTMX swaps the form (e.g. after a failed save).
 */
(() => {
    const ACTIVE_LINE = 140; // px from the top of the viewport
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

    const slug = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");

    const iconOf = (section) => {
        const icon = section.querySelector(".section-icon i");
        if (!icon) return "fa-circle";
        return Array.from(icon.classList).find((c) => c.startsWith("fa-") && !["fa-solid", "fa-regular"].includes(c)) || "fa-circle";
    };

    const build = (nav) => {
        const main = nav.closest(".qt-form-layout")?.querySelector(".qt-form-main");
        if (!main) return;
        const entries = [];
        main.querySelectorAll(".settings-card").forEach((section) => {
            const title = section.querySelector(".section-header h3");
            if (!title) return;
            if (!section.id) section.id = "section-" + slug(title.textContent.trim());

            const link = document.createElement("a");
            link.className = "qt-form-nav-link";
            link.href = "#" + section.id;
            const icon = document.createElement("i");
            icon.className = "fa-solid " + iconOf(section);
            icon.setAttribute("aria-hidden", "true");
            const label = document.createElement("span");
            label.textContent = title.textContent.trim();
            link.append(icon, label);
            // Same color as the section header
            const tone = getComputedStyle(section).getPropertyValue("--qt-c").trim();
            if (tone) link.style.setProperty("--qt-c", tone);

            link.addEventListener("click", (event) => {
                event.preventDefault();
                setActive(nav, link);
                section.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth", block: "start" });
                try { history.replaceState(null, "", "#" + section.id); } catch (_) { /* e.g. a <base> on another origin */ }
            });
            entries.push({ section, link });
        });

        const heading = document.createElement("p");
        heading.className = "qt-form-nav-title";
        heading.textContent = "Sections";
        nav.replaceChildren(heading, ...entries.map((e) => e.link));
        nav._qtEntries = entries;
        update(nav);
    };

    // The element that scrolls the form: the nearest scrollable ancestor (the
    // dashboard scrolls .content-body), or none when the window scrolls
    const scrollerOf = (nav) => {
        if (nav._qtScroller !== undefined) return nav._qtScroller;
        let el = nav.parentElement;
        while (el && el !== document.body) {
            const overflow = getComputedStyle(el).overflowY;
            if ((overflow === "auto" || overflow === "scroll") && el.scrollHeight > el.clientHeight) break;
            el = el.parentElement;
        }
        nav._qtScroller = el && el !== document.body ? el : null;
        return nav._qtScroller;
    };

    const setActive = (nav, link) => {
        nav.querySelectorAll(".qt-form-nav-link").forEach((a) => {
            const on = a === link;
            a.classList.toggle("is-active", on);
            if (on) a.setAttribute("aria-current", "true");
            else a.removeAttribute("aria-current");
        });
    };

    const update = (nav) => {
        const entries = nav._qtEntries || [];
        let active = null;
        const visible = entries.filter(({ section, link }) => {
            const shown = section.offsetParent !== null;
            link.hidden = !shown;
            return shown;
        });
        visible.forEach((entry) => {
            if (entry.section.getBoundingClientRect().top <= ACTIVE_LINE) active = entry;
        });
        // At the very end of the form the last section may never reach the line;
        // only once the page has been scrolled, so a short form starts on its first section
        const last = visible[visible.length - 1];
        const scroller = scrollerOf(nav);
        const scrolled = scroller ? scroller.scrollTop > 0 : window.scrollY > 0;
        if (scrolled && last && last.section.getBoundingClientRect().bottom <= window.innerHeight) active = last;
        setActive(nav, (active || visible[0] || {}).link);
    };

    // Throttled to one update per 50 ms while scrolling / mutating
    let timer = 0;
    const updateAll = () => {
        if (timer) return;
        timer = setTimeout(() => {
            timer = 0;
            document.querySelectorAll("[data-qt-form-nav]").forEach(update);
        }, 50);
    };

    const init = () => {
        document.querySelectorAll("[data-qt-form-nav]").forEach((nav) => {
            build(nav);
            // Sections shown / hidden by the page's scripts
            const main = nav.closest(".qt-form-layout")?.querySelector(".qt-form-main");
            if (main) new MutationObserver(updateAll).observe(main, { attributes: true, attributeFilter: ["style", "class", "hidden"], subtree: true });
        });
    };

    document.addEventListener("DOMContentLoaded", init);
    // capture: the dashboard may scroll an inner element instead of the window
    document.addEventListener("scroll", updateAll, { capture: true, passive: true });
    window.addEventListener("resize", updateAll);
    // After an HTMX swap, rebuild any menu whose sections were replaced
    document.addEventListener("htmx:afterSwap", () => {
        document.querySelectorAll("[data-qt-form-nav]").forEach((nav) => {
            const entries = nav._qtEntries || [];
            if (!entries.length || entries.some(({ section }) => !document.contains(section))) build(nav);
        });
    });
})();

/*
 * Modals (ui.modal, a native <dialog class="qt-modal">):
 *   data-qt-modal-open="id"   opens the dialog with that id
 *   data-qt-modal-close       closes the dialog it sits in
 *   a click on the backdrop closes it; Esc and focus are handled by <dialog>.
 * A dialog with data-qt-close-on-success closes after a successful HTMX
 * request from inside it. window.qtModal.open(id) / .close(id) for scripts.
 */
(() => {
    const open = (id) => {
        const dialog = document.getElementById(id);
        if (dialog && typeof dialog.showModal === "function" && !dialog.open) dialog.showModal();
        return dialog;
    };
    const close = (target) => {
        const dialog = typeof target === "string" ? document.getElementById(target) : target;
        if (dialog && dialog.open) dialog.close();
    };
    window.qtModal = { open, close };

    document.addEventListener("click", (event) => {
        const opener = event.target.closest("[data-qt-modal-open]");
        if (opener) {
            event.preventDefault();
            open(opener.dataset.qtModalOpen);
            return;
        }
        const closer = event.target.closest("[data-qt-modal-close]");
        if (closer) {
            close(closer.closest("dialog"));
            return;
        }
        // A click on the dialog element itself (not its content) is the backdrop
        if (event.target instanceof HTMLDialogElement && event.target.classList.contains("qt-modal")) {
            const box = event.target.getBoundingClientRect();
            const inside = event.clientX >= box.left && event.clientX <= box.right
                && event.clientY >= box.top && event.clientY <= box.bottom;
            if (!inside) close(event.target);
        }
    });

    document.addEventListener("htmx:afterRequest", (event) => {
        const dialog = event.target.closest?.("dialog.qt-modal[data-qt-close-on-success]");
        if (dialog && event.detail.successful) close(dialog);
    });
})();

/*
 * Shared form & filter helpers:
 *   1. [data-qt-password-toggle="fieldId"] toggles password visibility (+ legacy window.togglePasswordVisibility)
 *   2. input[type="file"][data-qt-max-kb] enforces file size limit (+ legacy window.checkImageSize)
 *   3. select[data-filter-auto] auto-submits filter forms and optionally resets a dependent select
 */
(() => {
    const togglePassword = (fieldId, button) => {
        const input = typeof fieldId === "string" ? document.getElementById(fieldId) : fieldId;
        if (!input || !button) return;
        const icon = button.querySelector("i");
        const hidden = input.type === "password";
        input.type = hidden ? "text" : "password";
        if (icon) {
            icon.classList.toggle("fa-eye", !hidden);
            icon.classList.toggle("fa-eye-slash", hidden);
        }
        button.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
    };
    window.togglePasswordVisibility = togglePassword;

    const validateFileSize = (input, maxKb = 100) => {
        if (!input?.files?.length) return true;
        const limitKb = Number(input.dataset.qtMaxKb || maxKb || 100);
        if (input.files[0].size > limitKb * 1024) {
            const msg = `Maximum allowed image size is ${limitKb}KB.`;
            if (typeof window.showErrorPopup === "function") {
                window.showErrorPopup(msg, "Image Too Large", "warning");
            } else if (window.Swal) {
                Swal.fire({ icon: "warning", title: "Image Too Large", text: msg, confirmButtonColor: "#4f6ef7" });
            } else {
                alert(msg);
            }
            input.value = "";
            return false;
        }
        return true;
    };
    window.checkImageSize = validateFileSize;

    document.addEventListener("click", (event) => {
        const toggleBtn = event.target.closest("[data-qt-password-toggle]");
        if (!toggleBtn) return;
        const fieldId = toggleBtn.dataset.qtPasswordToggle;
        const input = fieldId ? document.getElementById(fieldId) : toggleBtn.closest(".password-wrapper")?.querySelector("input");
        togglePassword(input, toggleBtn);
    });

    document.addEventListener("change", (event) => {
        const target = event.target;
        if (target instanceof HTMLInputElement && target.type === "file" && target.dataset.qtMaxKb) {
            validateFileSize(target);
            return;
        }
        if (target instanceof HTMLSelectElement && target.hasAttribute("data-filter-auto")) {
            const reset = target.dataset.filterReset;
            if (reset && target.form) {
                const other = target.form.querySelector(`[name="${reset}"]`);
                if (other) other.value = "";
            }
            target.form?.submit();
        }
    });
})();

/*
 * Non-editable / locked <select> guard:
 * HTML ignores `readonly` on <select>, and clicking a <label for="..."> still
 * focuses a `pointer-events: none` select so keyboard arrows can change it.
 * Lock every select carrying aria-disabled="true", aria-readonly="true",
 * readonly, or .cf-locked inside .qt-page (preserving form submission and
 * programmatic updates such as auto Milk Type).
 */
(() => {
    const LOCKED_SELECTOR = '.qt-page select[aria-disabled="true"], .qt-page select[aria-readonly="true"], .qt-page select[readonly], .qt-page select.cf-locked';

    const isLockedSelect = (el) => el instanceof HTMLSelectElement && el.matches(LOCKED_SELECTOR);

    const rememberAll = (root = document) => {
        root.querySelectorAll(LOCKED_SELECTOR).forEach((select) => {
            if (!select.hasAttribute("tabindex")) select.setAttribute("tabindex", "-1");
            select.dataset.qtLockedIdx = String(select.selectedIndex);
        });
    };

    document.addEventListener("DOMContentLoaded", () => rememberAll(document));
    document.addEventListener("htmx:afterSwap", (event) => rememberAll(event.target));

    const blockPointer = (event) => {
        if (!isLockedSelect(event.target)) return;
        event.preventDefault();
        event.stopImmediatePropagation();
    };
    document.addEventListener("pointerdown", blockPointer, true);
    document.addEventListener("mousedown", blockPointer, true);

    document.addEventListener("focusin", (event) => {
        if (!isLockedSelect(event.target)) return;
        event.target.dataset.qtLockedIdx = String(event.target.selectedIndex);
        event.target.blur();
    }, true);

    document.addEventListener("keydown", (event) => {
        if (!isLockedSelect(event.target)) return;
        if (event.key !== "Tab") {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener("change", (event) => {
        const target = event.target;
        if (!isLockedSelect(target)) return;
        if (event.isTrusted && target.dataset.qtLockedIdx !== undefined) {
            target.selectedIndex = Number(target.dataset.qtLockedIdx);
            event.stopImmediatePropagation();
        } else {
            target.dataset.qtLockedIdx = String(target.selectedIndex);
        }
    }, true);
})();

/*
 * Light / Dark theme switcher:
 *   Persists "qt-theme" ("light" | "dark") in localStorage, updates
 *   html[data-theme], syncs #theme-toggle-btn in the top bar, and emits
 *   "qt:themechange" so charts/canvas components can redraw immediately.
 */
(() => {
    const STORAGE_KEY = "qt-theme";

    const get = () => {
        const current = document.documentElement.getAttribute("data-theme");
        if (current === "dark" || current === "light") return current;
        try {
            return localStorage.getItem(STORAGE_KEY) === "dark" ? "dark" : "light";
        } catch (_) {
            return "light";
        }
    };

    const syncButton = (mode) => {
        const btn = document.getElementById("theme-toggle-btn");
        const label = document.getElementById("theme-toggle-label");
        const isDark = mode === "dark";
        const nextLabel = isDark ? "Light" : "Dark";
        const nextTitle = isDark ? "Switch to light theme" : "Switch to dark theme";
        if (btn) {
            btn.setAttribute("aria-pressed", String(isDark));
            btn.setAttribute("aria-label", nextTitle);
            btn.setAttribute("title", nextTitle);
        }
        if (label) label.textContent = nextLabel;
        const meta = document.getElementById("qt-theme-color");
        if (meta) meta.setAttribute("content", isDark ? "#161619" : "#4f6ef7");
    };

    const set = (mode, persist = true) => {
        const next = mode === "dark" ? "dark" : "light";
        document.documentElement.setAttribute("data-theme", next);
        if (persist) {
            try { localStorage.setItem(STORAGE_KEY, next); } catch (_) { /* private mode */ }
        }
        syncButton(next);
        window.dispatchEvent(new CustomEvent("qt:themechange", { detail: { theme: next } }));
        return next;
    };

    const toggle = () => set(get() === "dark" ? "light" : "dark", true);

    window.qtTheme = { get, set, toggle };

    document.addEventListener("DOMContentLoaded", () => syncButton(get()));
})();
