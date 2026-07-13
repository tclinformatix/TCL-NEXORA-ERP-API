"""
Vendor capability matching.

Answers "which vendors can deliver THESE items?" by matching a set of requested
items against `VendorCapability` on three tiers:

    1. ITEM / SERVICE      -> the vendor tagged that exact item
    2. ITEM_SUBCATEGORY    -> the vendor tagged the item's sub-category
    3. ITEM_CATEGORY       -> the vendor tagged the item's category

Tier 2 and 3 are the payoff of category-level tagging: a vendor tagged only with
"Cement (category)" is correctly credited for delivering "Cement OPC 53".

Lives in `supplier_management` because this app owns `VendorCapability`.
Procurement calls into it (that dependency direction already exists — e.g.
`rfq_utils.py` imports `Supplier` from here).
"""

from django.core.exceptions import ValidationError
from django.db.models import Q

from ..models import Vendor, VendorCapability
from snapshot.models import CompanyModelSnapShot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)


# How a vendor came to cover an item, strongest first. Exact item beats a
# sub-category tag, which beats a broad category tag.
VIA_ITEM = 'ITEM'
VIA_SUBCATEGORY = 'SUBCATEGORY'
VIA_CATEGORY = 'CATEGORY'

_VIA_RANK = {VIA_ITEM: 0, VIA_SUBCATEGORY: 1, VIA_CATEGORY: 2}

MATCH_FULL = 'full'
MATCH_PARTIAL = 'partial'
MATCH_NONE = 'none'


class VendorMatchUtils:
    """Match company vendors against a set of requested item ids."""

    def __init__(self, request=None):
        self.request = request

    def _get_user_company(self):
        try:
            return UserAccessServiceUtils(self.request).get_scoped_company()
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")

    # ------------------------------------------------------------------ items

    def _resolve_items(self, company, item_ids):
        """{item_id: {label, sku, sub_category_id, category_id}} for the request."""
        from inventory_management.models import Item

        rows = Item.objects.filter(company=company, id__in=item_ids).values(
            'id', 'name', 'sku', 'sub_category_id', 'sub_category__category_id',
        )
        return {
            str(r['id']): {
                'id': str(r['id']),
                'label': r['name'],
                'sku': r['sku'],
                'sub_category_id': r['sub_category_id'],
                'category_id': r['sub_category__category_id'],
            }
            for r in rows
        }

    # ---------------------------------------------------------------- matching

    def match_vendors_for_items(self, company, item_ids, include_unmatched=True):
        """Return every active vendor of the company, annotated with what it can
        deliver from `item_ids`, ranked best-match-first.

        `include_unmatched=True` keeps vendors with no matching capability in the
        list (coverage 0) so a speculative RFQ to a new/untagged vendor is still
        possible — the frontend sorts them last and can filter them out.
        """
        item_ids = [str(i) for i in (item_ids or []) if i]
        items = self._resolve_items(company, item_ids) if item_ids else {}
        total_items = len(items)

        sub_cat_ids = {v['sub_category_id'] for v in items.values() if v['sub_category_id']}
        cat_ids = {v['category_id'] for v in items.values() if v['category_id']}
        resolved_item_ids = list(items.keys())

        # vendor_id -> { item_id -> match dict }   (one query, never per-vendor)
        coverage = {}
        if total_items:
            capabilities = VendorCapability.objects.filter(
                Q(company=company) & (
                    Q(capability_type__in=[
                        VendorCapability.CapabilityType.ITEM,
                        VendorCapability.CapabilityType.SERVICE,
                    ], item_id__in=resolved_item_ids)
                    | Q(capability_type=VendorCapability.CapabilityType.ITEM_SUBCATEGORY,
                        item_sub_category_id__in=sub_cat_ids)
                    | Q(capability_type=VendorCapability.CapabilityType.ITEM_CATEGORY,
                        item_category_id__in=cat_ids)
                )
            ).values(
                'vendor_id', 'capability_type', 'item_id',
                'item_category_id', 'item_sub_category_id',
                'is_preferred', 'lead_time_days', 'price',
            )

            for cap in capabilities:
                vendor_id = str(cap['vendor_id'])
                # Which of the requested items does this single capability cover?
                if cap['capability_type'] in (
                    VendorCapability.CapabilityType.ITEM, VendorCapability.CapabilityType.SERVICE,
                ):
                    covered, via = [str(cap['item_id'])], VIA_ITEM
                elif cap['capability_type'] == VendorCapability.CapabilityType.ITEM_SUBCATEGORY:
                    covered = [
                        i for i, meta in items.items()
                        if meta['sub_category_id'] == cap['item_sub_category_id']
                    ]
                    via = VIA_SUBCATEGORY
                else:  # ITEM_CATEGORY
                    covered = [
                        i for i, meta in items.items()
                        if meta['category_id'] == cap['item_category_id']
                    ]
                    via = VIA_CATEGORY

                bucket = coverage.setdefault(vendor_id, {})
                for item_id in covered:
                    if item_id not in items:
                        continue
                    existing = bucket.get(item_id)
                    # Keep the strongest explanation if several capabilities hit
                    # the same item (e.g. tagged both the item and its category).
                    if existing and _VIA_RANK[existing['via']] <= _VIA_RANK[via]:
                        continue
                    bucket[item_id] = {
                        'item_id': item_id,
                        'label': items[item_id]['label'],
                        'sku': items[item_id]['sku'],
                        'via': via,
                        'is_preferred': bool(cap['is_preferred']),
                        'lead_time_days': cap['lead_time_days'],
                        'price': str(cap['price']) if cap['price'] is not None else None,
                    }

        # Total tag count per vendor, for the muted "+N more" pill.
        total_caps = {}
        for row in VendorCapability.objects.filter(company=company).values('vendor_id'):
            key = str(row['vendor_id'])
            total_caps[key] = total_caps.get(key, 0) + 1

        vendors = Vendor.objects.filter(company=company, is_active=True).values(
            'id', 'supplier_name', 'vendor_code',
        )

        results = []
        for v in vendors:
            vendor_id = str(v['id'])
            matched = list(coverage.get(vendor_id, {}).values())
            matched.sort(key=lambda m: (_VIA_RANK[m['via']], m['label'] or ''))
            matched_count = len(matched)

            if not include_unmatched and matched_count == 0:
                continue

            if total_items and matched_count >= total_items:
                level = MATCH_FULL
            elif matched_count:
                level = MATCH_PARTIAL
            else:
                level = MATCH_NONE

            results.append({
                'id': vendor_id,
                'vendor_name': v['supplier_name'],
                # kept for consumers that still speak the legacy key
                'supplier_name': v['supplier_name'],
                'vendor_code': v['vendor_code'],
                'matched_count': matched_count,
                'total_items': total_items,
                'coverage_pct': round(matched_count / total_items * 100) if total_items else 0,
                'match_level': level,
                'matched_items': matched,
                'other_capability_count': max(total_caps.get(vendor_id, 0) - matched_count, 0),
                'is_preferred_any': any(m['is_preferred'] for m in matched),
            })

        # full -> coverage desc -> preferred -> name
        level_rank = {MATCH_FULL: 0, MATCH_PARTIAL: 1, MATCH_NONE: 2}
        results.sort(key=lambda r: (
            level_rank[r['match_level']],
            -r['matched_count'],
            not r['is_preferred_any'],
            (r['vendor_name'] or '').lower(),
        ))
        return {'items': list(items.values()), 'suppliers': results}
