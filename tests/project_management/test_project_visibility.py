"""What a user creates under Project Management must show up in their lists.

* The project type list joined through projects, so a new type was hidden until
  a project used it.
* The project form offered every location of the company while the list shows
  only the user's, so a new project could be hidden from its creator.
"""
from unittest.mock import patch

from project_management.models import Project, ProjectType
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot

from .planning_and_forecasting.base import PlanningAPITestBase

TYPES = '/api/project-management/project-types/'
PROJECTS = '/api/project-management/projects/'


class ProjectVisibilityTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mine = LocationModelSnapshot.objects.create(
            reference_id='20', company_reference_id='2', location_name='Agro Site')
        self.other = LocationModelSnapshot.objects.create(
            reference_id='21', company_reference_id='2', location_name='Agro Other')
        self.enterContext(patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location',
            return_value=(self.mine, [self.mine])))
        self.project_type = ProjectType.objects.create(company=self.company_02, type_name='Residential')

    def _get(self, url, **params):
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def _type_names(self, company, **params):
        data = self._get(f'{TYPES}fetch-project-types/', company_id=str(company.id), **params)
        return [row['type_name'] for row in data['results']]

    def _create(self, location):
        return self.client.post(f'{PROJECTS}create-project/', {
            'project_name': 'Agro Shed', 'project_type': str(self.project_type.id),
            'project_location': str(location.id),
        }, format='json')

    def test_a_created_type_is_listed_under_its_own_company_only(self):
        response = self.client.post(f'{TYPES}create-project-type/', {
            'company': str(self.company_02.id), 'type_name': 'Cold Storage'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self._type_names(self.company_02), ['Cold Storage', 'Residential'])
        self.assertEqual(self._type_names(self.company_01), [])

    def test_types_are_searched_by_name(self):
        ProjectType.objects.create(company=self.company_02, type_name='Cold Storage')
        self.assertEqual(self._type_names(self.company_02, search='resid'), ['Residential'])

    def test_a_type_with_several_projects_is_listed_once(self):
        for code in ('P-1', 'P-2'):
            Project.objects.create(project_code=code, project_type=self.project_type,
                                   project_location=self.mine, project_name=code)
        self.assertEqual(self._type_names(self.company_02), ['Residential'])

    def test_the_project_form_offers_only_the_users_locations(self):
        data = self._get('/api/project-management/project-management-utils/project/utils/',
                         location='true', company_id=str(self.company_02.id))
        self.assertEqual([row['location_name'] for row in data['location']['results']], ['Agro Site'])

    def test_a_created_project_is_listed(self):
        self.assertEqual(self._create(self.mine).status_code, 201)
        data = self._get(f'{PROJECTS}fetch-projects/', company_id=str(self.company_02.id))
        self.assertEqual([row['project_name'] for row in data['results']], ['Agro Shed'])

    def test_a_project_cannot_be_created_at_another_location(self):
        response = self._create(self.other)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(Project.objects.exists())

    def test_a_project_cannot_be_moved_to_another_location(self):
        code = self._create(self.mine).json()['project_code']
        response = self.client.put(f'{PROJECTS}{code}/update-project/',
                                   {'project_location': str(self.other.id)}, format='json')
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(Project.objects.get(pk=code).project_location, self.mine)

    def test_projects_filter_by_location_and_manager_under_either_name(self):
        self.enterContext(patch(
            'system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location',
            return_value=(self.mine, [self.mine, self.other])))
        manager = EmployeeModelSnapshot.objects.create(
            employee_id='EMP-002', employee_full_name='Bob', company_reference_id='2')
        Project.objects.create(project_code='P-1', project_type=self.project_type, project_name='One',
                               project_location=self.mine, manager=manager)
        Project.objects.create(project_code='P-2', project_type=self.project_type, project_name='Two',
                               project_location=self.other, manager=self.employee_01)
        for params, expected in (
            ({}, ['P-1', 'P-2']),
            ({'location_id': str(self.mine.id)}, ['P-1']),
            ({'location': str(self.mine.id)}, ['P-1']),
            ({'manager_id': 'EMP-001'}, ['P-2']),
            ({'manager': 'EMP-001'}, ['P-2']),
            ({'location_id': str(self.mine.id), 'manager_id': 'EMP-001'}, []),
        ):
            with self.subTest(params):
                data = self._get(f'{PROJECTS}fetch-projects/', company_id=str(self.company_02.id), **params)
                self.assertEqual([row['project_code'] for row in data['results']], expected)
