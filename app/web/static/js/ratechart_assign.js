/*
 * Shared drag-and-drop and ordering logic for VLCC & MCC rate chart assignment.
 * Expects window.rcAssignConfig = { selectId, payloadKey, endpoint, containerId, unitLabel }.
 */
(function () {
    let dragSrcEl = null;

    window.onDragStart = function (e) {
        dragSrcEl = e.currentTarget;
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', e.currentTarget.id);
        e.currentTarget.classList.add('dragging');
    };

    window.onDragOver = function (e) {
        e.preventDefault();
        e.currentTarget.classList.add('drag-over');
        return false;
    };

    window.onDragLeave = function (boxId) {
        const box = document.getElementById(boxId);
        if (box) box.classList.remove('drag-over');
    };

    window.onDrop = function (e, targetBoxId) {
        e.preventDefault();
        const targetBox = document.getElementById(targetBoxId);
        if (targetBox) targetBox.classList.remove('drag-over');
        if (!dragSrcEl) return;

        if (targetBoxId === 'assigned-box') {
            window.assignSingleChart(dragSrcEl.id);
        } else if (targetBoxId === 'pool-box') {
            window.removeSingleChart(dragSrcEl.id);
        }

        dragSrcEl.classList.remove('dragging');
        dragSrcEl = null;
    };

    window.assignSingleChart = function (chartElId) {
        const el = document.getElementById(chartElId);
        const assignedBox = document.getElementById('assigned-box');
        if (!el || !assignedBox) return;

        el.querySelector('.btn-tap-action')?.remove();

        const actionsDiv = document.createElement('div');
        actionsDiv.className = 'qt-chart-item-actions';
        actionsDiv.innerHTML = `
            <button type="button" onclick="moveChartOrder('${chartElId}', 'up')" class="qt-icon-btn" title="Move up" aria-label="Move up"><i class="fa-solid fa-chevron-up" aria-hidden="true"></i></button>
            <button type="button" onclick="moveChartOrder('${chartElId}', 'down')" class="qt-icon-btn" title="Move down" aria-label="Move down"><i class="fa-solid fa-chevron-down" aria-hidden="true"></i></button>
            <button type="button" onclick="removeSingleChart('${chartElId}')" class="qt-icon-btn qt-icon-btn--danger btn-tap-action" title="Remove chart" aria-label="Remove chart"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
        `;
        el.appendChild(actionsDiv);
        assignedBox.appendChild(el);
        window.updateCounts();
    };

    window.removeSingleChart = function (chartElId) {
        const el = document.getElementById(chartElId);
        const poolBox = document.getElementById('pool-box');
        if (!el || !poolBox) return;

        el.querySelector('.qt-chart-item-actions')?.remove();
        el.querySelector('.btn-tap-action')?.remove();

        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.className = 'qt-btn qt-btn--ghost qt-btn--sm btn-tap-action';
        addBtn.title = 'Assign chart';
        addBtn.setAttribute('onclick', `assignSingleChart('${chartElId}')`);
        addBtn.innerHTML = '<i class="fa-solid fa-plus" aria-hidden="true"></i> Assign';
        el.appendChild(addBtn);

        poolBox.appendChild(el);
        window.updateCounts();
    };

    window.moveChartOrder = function (chartElId, direction) {
        const el = document.getElementById(chartElId);
        if (!el) return;
        const isEmpty = (node) => node && (node.classList.contains('qt-drag-empty') || node.classList.contains('empty-state'));
        if (direction === 'up' && el.previousElementSibling && !isEmpty(el.previousElementSibling)) {
            el.parentNode.insertBefore(el, el.previousElementSibling);
        } else if (direction === 'down' && el.nextElementSibling && !isEmpty(el.nextElementSibling)) {
            el.parentNode.insertBefore(el.nextElementSibling, el);
        }
        window.updateCounts();
    };

    window.assignAllCharts = function () {
        const poolBox = document.getElementById('pool-box');
        if (!poolBox) return;
        const items = Array.from(poolBox.querySelectorAll('.chart-item')).filter((item) => !item.hidden);
        items.forEach((item) => window.assignSingleChart(item.id));
    };

    window.removeAllCharts = function () {
        const assignedBox = document.getElementById('assigned-box');
        if (!assignedBox) return;
        const items = Array.from(assignedBox.querySelectorAll('.chart-item'));
        items.forEach((item) => window.removeSingleChart(item.id));
    };

    window.filterPoolCharts = function (query) {
        const q = (query || '').toLowerCase().trim();
        const poolBox = document.getElementById('pool-box');
        if (!poolBox) return;
        poolBox.querySelectorAll('.chart-item').forEach((item) => {
            const name = (item.dataset.name || item.textContent).toLowerCase();
            item.hidden = !name.includes(q);
        });
    };

    window.updateCounts = function () {
        const poolBox = document.getElementById('pool-box');
        const assignedBox = document.getElementById('assigned-box');
        const poolItems = poolBox ? poolBox.querySelectorAll('.chart-item') : [];
        const assignedItems = assignedBox ? assignedBox.querySelectorAll('.chart-item') : [];

        const poolCountEl = document.getElementById('pool-count');
        const assignedCountEl = document.getElementById('assigned-count');
        if (poolCountEl) poolCountEl.textContent = poolItems.length;
        if (assignedCountEl) assignedCountEl.textContent = assignedItems.length;

        const poolEmpty = document.getElementById('pool-empty');
        const assignedEmpty = document.getElementById('assigned-empty');
        if (poolEmpty) poolEmpty.hidden = poolItems.length > 0;
        if (assignedEmpty) assignedEmpty.hidden = assignedItems.length > 0;

        assignedItems.forEach((item, index) => {
            const nameWrapper = item.querySelector('.qt-chart-item-lead') || item.querySelector('div:first-child');
            if (!nameWrapper) return;
            let chip = nameWrapper.querySelector('.type-chip');
            if (!chip) {
                chip = document.createElement('span');
                chip.className = 'type-chip';
                const grip = nameWrapper.querySelector('.grip');
                if (grip) grip.after(chip);
                else nameWrapper.prepend(chip);
            }
            chip.textContent = index + 1;
        });

        poolItems.forEach((item) => {
            item.querySelector('.type-chip')?.remove();
        });
    };

    window.saveAssignments = async function () {
        const cfg = window.rcAssignConfig || {};
        const targetId = document.getElementById(cfg.selectId)?.value;
        const unitLabel = cfg.unitLabel || 'center';

        if (!targetId) {
            Swal.fire({
                icon: 'warning',
                title: `Please select ${unitLabel}`,
                text: `Please select a target ${unitLabel} before saving assignments.`,
                confirmButtonColor: '#2563eb',
            });
            return;
        }

        const chartIds = Array.from(document.querySelectorAll('#assigned-box .chart-item')).map((el) => el.dataset.id);
        const payload = { [cfg.payloadKey]: targetId, chart_ids: chartIds };

        try {
            const res = await fetch(cfg.endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (res.ok) {
                Swal.fire({
                    icon: 'success',
                    title: 'Saved successfully!',
                    text: `${chartIds.length} rate chart(s) assigned to ${unitLabel}.`,
                    timer: 2000,
                    showConfirmButton: false,
                });
            } else {
                Swal.fire({
                    icon: 'error',
                    title: 'Save failed',
                    text: 'Could not save rate chart assignments. Please try again.',
                    confirmButtonColor: '#ef4444',
                });
            }
        } catch (err) {
            Swal.fire({
                icon: 'error',
                title: 'Network error',
                text: 'Connection failed. Please check your network connection.',
                confirmButtonColor: '#ef4444',
            });
        }
    };

    document.body.addEventListener('htmx:afterSwap', function (evt) {
        const cfg = window.rcAssignConfig || {};
        if (evt.detail.target && evt.detail.target.id === cfg.containerId) {
            window.updateCounts();
        }
    });
})();
