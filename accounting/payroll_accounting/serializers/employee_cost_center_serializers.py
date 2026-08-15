"""
Serializers for PayrollEmployeeCostCenter — the cost center a human assigned to one employee.
"""

from rest_framework import serializers

from accounting.payroll_accounting.models import PayrollEmployeeCostCenter


class PayrollEmployeeCostCenterListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True, default=None)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True, default=None)
    employee_department = serializers.CharField(source='employee.employee_department_name', read_only=True, default=None)
    employee_designation = serializers.CharField(source='employee.employee_designation_title', read_only=True, default=None)
    working_location_id = serializers.CharField(source='employee.working_location_id', read_only=True, default=None)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, default=None)
    assignment_reason_display = serializers.CharField(source='get_assignment_reason_display', read_only=True, default=None)

    class Meta:
        model = PayrollEmployeeCostCenter
        fields = [
            'id', 'company', 'company_name',
            'employee', 'employee_name', 'employee_department', 'employee_designation',
            'working_location_id',
            'cost_center', 'cost_center_name',
            'assignment_reason', 'assignment_reason_display',
            'is_active', 'created_at', 'updated_at',
        ]


class _EmployeeCostCenterValidationMixin:
    def validate(self, attrs):
        errors = {}

        company = attrs.get('company') or getattr(self.instance, 'company', None)
        cost_center = attrs.get('cost_center') or getattr(self.instance, 'cost_center', None)
        employee = attrs.get('employee') or getattr(self.instance, 'employee', None)

        # Scoping. Without these an id from another company could route one company's
        # salary expense into another's ledger.
        if company and cost_center and cost_center.company_id not in (None, company.id):
            errors['cost_center'] = 'That cost center belongs to a different company.'
        if company and employee and employee.company_reference_id != company.reference_id:
            errors['employee'] = 'That employee belongs to a different company.'

        if cost_center is not None and not cost_center.is_active:
            errors['cost_center'] = (
                f"'{cost_center.cost_center_name}' is inactive. Pick an active cost center — "
                "payroll would otherwise be charged to a center nobody is reporting on."
            )

        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class PayrollEmployeeCostCenterCreateSerializer(
    _EmployeeCostCenterValidationMixin, serializers.ModelSerializer
):
    class Meta:
        model = PayrollEmployeeCostCenter
        fields = ['company', 'employee', 'cost_center', 'assignment_reason', 'is_active']


class PayrollEmployeeCostCenterUpdateSerializer(
    _EmployeeCostCenterValidationMixin, serializers.ModelSerializer
):
    """
    ``company`` and ``employee`` are the identity of the row and are not writable — changing
    the employee would silently re-point someone else's payroll rather than editing this one.
    """

    class Meta:
        model = PayrollEmployeeCostCenter
        fields = ['cost_center', 'is_active']
