from django.contrib.contenttypes.models import ContentType
from snapshot.models import EmployeeModelSnapshot 
from tests.db.base import TestBaseDatabase
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer

class TestERPSignatoryEngine(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.employee_01 = EmployeeModelSnapshot.objects.create(
            employee_id="E001",
            employee_full_name="Alice Johnson",
            company_name=self.company_01.company_name
        )
        self.employee_02 = EmployeeModelSnapshot.objects.create(
            employee_id="E002",
            employee_full_name="Bob Smith",
            company_name=self.company_01.company_name
        )
        self.task_content_type = ContentType.objects.get_for_model(EmployeeModelSnapshot)

    def test_create_engine_valid(self):
        engine = ERPSignatoryEngine.objects.create(
            company=self.company_01,
            location=self.location_01,
            task_content_type=self.task_content_type,
            name="Purchase Approval Engine",
            description="Engine for approving purchase orders",
            is_active=True,
            allow_time_limit=True,
            time_limit="01:00:00",
            allow_project_manager_first_signatory=True,
            allow_roles_to_override=True,
            allow_project_manager_override=True
        )

        layer = ERPSignatoryLayer.objects.create(
            engine=engine,
            layer_number=1,
            name="Manager Approval",
            can_override=False
        )
        layer.add_signatories(self.employee_01, self.employee_02)

        # Assertions
        engine_from_db = ERPSignatoryEngine.objects.get(id=engine.id)
        layer_from_db = engine_from_db.layers.first()
        self.assertEqual(engine_from_db.company, self.company_01)
        self.assertEqual(layer_from_db.signatories.count(), 2)
