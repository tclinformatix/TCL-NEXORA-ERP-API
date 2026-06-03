(function ($) {
    'use strict';

    // ── Resolve AJAX endpoint URL ─────────────────────────────────────────────
    // Primary: read the URL injected by change_form.html via the data-url span.
    // Fallback: derive from current page URL (add / change patterns).
    function getAjaxUrl() {
        var el = document.getElementById('line-items-ajax-url');
        if (el && el.dataset && el.dataset.url) {
            return el.dataset.url;
        }
        var path = window.location.pathname;
        var base = path.replace(/\/(add|[^\/]+\/change)\/$/, '/');
        return base + 'get-requisition-line-items/';
    }

    // ── Repopulate the "Available" (left) side of filter_horizontal ──────────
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

        // Rebuild the DOM select
        $from.empty();
        $.each(items || [], function (_, item) {
            if (!chosenIds[item.id]) {
                $from.append(new Option(item.text, item.id));
            }
        });

        // Sync Django's SelectBox cache so filter_horizontal stays consistent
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

        // Primary: change event fired by Django's popup dismissal (all versions)
        $input.on('change', function () {
            var val = $(this).val().trim();
            console.log('[LineItems] Change event. Value:', val);
            fetchLineItems(val);
        });

        // Intercept dismissRelatedObjectLookupPopup (Django 2.x – 5.x)
        var _origNew = window.dismissRelatedObjectLookupPopup;
        if (typeof _origNew === 'function') {
            window.dismissRelatedObjectLookupPopup = function (win, chosenId) {
                _origNew.call(this, win, chosenId);
                if (win.name === 'id_requisition_no') {
                    console.log('[LineItems] dismissRelatedObjectLookupPopup. ID:', chosenId);
                    fetchLineItems(String(chosenId));
                }
            };
        }

        // Intercept legacy dismissRelatedLookupPopup (older Django versions)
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
