(function ($) {
    'use strict';

    // ── Derive the AJAX endpoint from the current page URL ───────────────────
    // /admin/.../requisitionraisedforpo/add/        → .../requisitionraisedforpo/
    // /admin/.../requisitionraisedforpo/<pk>/change/ → .../requisitionraisedforpo/
    function getAjaxUrl() {
        var path = window.location.pathname;
        var base = path.replace(/\/(add|[^\/]+\/change)\/$/, '/');
        return base + 'get-requisition-line-items/';
    }

    // ── Repopulate the "Available" (left) side of filter_horizontal ──────────
    // Also syncs Django's SelectBox internal cache so the widget stays
    // consistent when the user searches / filters inside the dual-select.
    function populateAvailableItems(items) {
        var fromId = 'id_requisition_line_items_from';
        var toId   = 'id_requisition_line_items_to';
        var $from  = $('#' + fromId);
        var $to    = $('#' + toId);

        if (!$from.length) {
            console.error('[LineItems] #' + fromId + ' not found.');
            return;
        }

        // IDs already in the "Chosen" side — skip them on the available side
        var chosenIds = {};
        $to.find('option').each(function () {
            chosenIds[$(this).val()] = true;
        });

        // 1. Rebuild the DOM select
        $from.empty();
        $.each(items || [], function (_, item) {
            if (!chosenIds[item.id]) {
                $from.append(new Option(item.text, item.id));
            }
        });

        // 2. Sync Django's SelectBox cache so filter_horizontal doesn't
        //    overwrite our options the next time it redraws (e.g. on search).
        if (window.SelectBox) {
            SelectBox.cache[fromId] = [];
            $from.find('option').each(function () {
                SelectBox.cache[fromId].push({
                    value:     $(this).val(),
                    text:      $(this).text(),
                    displayed: 1
                });
            });
            SelectBox.redisplay(fromId);
        }

        console.log('[LineItems] Loaded ' + (items || []).length + ' item(s).');
    }

    // ── Fetch line items for a given requisition ID ──────────────────────────
    function fetchLineItems(requisitionId) {
        if (!requisitionId) {
            populateAvailableItems([]);
            return;
        }

        var url = getAjaxUrl();
        console.log('[LineItems] Fetching for requisition:', requisitionId, '| URL:', url);

        $.ajax({
            url:    url,
            method: 'GET',
            data:   { requisition_id: requisitionId },
            success: function (data) {
                populateAvailableItems(data.items || []);
            },
            error: function (xhr, status, err) {
                console.error('[LineItems] AJAX error:', status, err);
                console.error('[LineItems] Response:', xhr.status, xhr.responseText);
            }
        });
    }

    // ── Bootstrap ────────────────────────────────────────────────────────────
    $(document).ready(function () {
        var $input = $('#id_requisition_no');

        if (!$input.length) {
            return;  // not on this model's change/add page
        }

        console.log('[LineItems] Initialised. Current value:', $input.val());

        // Primary path: Django 5.x dismissRelatedObjectLookupPopup fires a
        // jQuery change event on the input — this handler catches it.
        $input.on('change', function () {
            var val = $(this).val().trim();
            console.log('[LineItems] Change event. Value:', val);
            fetchLineItems(val);
        });

        // Fallback: intercept legacy dismiss name used in older Django versions
        // (those do NOT always fire a change event, so we hook explicitly).
        var _origLegacy = window.dismissRelatedLookupPopup;
        if (typeof _origLegacy === 'function') {
            window.dismissRelatedLookupPopup = function (win, chosenId) {
                _origLegacy.call(this, win, chosenId);
                if (win.name === 'id_requisition_no') {
                    console.log('[LineItems] Legacy popup dismissed. ID:', chosenId);
                    fetchLineItems(String(chosenId));
                }
            };
        }

        // Pre-load line items when editing an existing record
        var existing = $input.val().trim();
        if (existing) {
            console.log('[LineItems] Pre-loading for existing value:', existing);
            fetchLineItems(existing);
        }
    });

}(django.jQuery));
