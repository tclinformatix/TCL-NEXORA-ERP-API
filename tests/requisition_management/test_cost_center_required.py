"""Cost center is mandatory for requisitions raised or edited through the API."""
from django.test import TestCase

from requisition_management.models import Requisition
from requisition_management.serializers.requisition_serializers import (
    RequisitionCreateSerializer, RequisitionUpdateSerializer,
)


class CostCenterRequiredTests(TestCase):

    def test_create_needs_a_cost_center(self):
        for data in ({}, {'cost_center': None}):
            serializer = RequisitionCreateSerializer(data=data)
            self.assertFalse(serializer.is_valid())
            self.assertIn('cost_center', serializer.errors)

    def test_an_older_draft_without_one_must_pick_one_on_edit(self):
        draft = Requisition(requisition_status='DRAFT')
        serializer = RequisitionUpdateSerializer(draft, data={'priority': 'HIGH'}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn('cost_center', serializer.errors)

    def test_it_cannot_be_cleared(self):
        draft = Requisition(requisition_status='DRAFT')
        serializer = RequisitionUpdateSerializer(draft, data={'cost_center': None}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn('cost_center', serializer.errors)
