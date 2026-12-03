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
