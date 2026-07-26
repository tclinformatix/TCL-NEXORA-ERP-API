# MetadataBuilder — Query Param Reference for UI Integration

`system_manager/utils/metadata_builder.py`

`MetadataBuilder` is the helper backend features use to build "metadata"
responses for dropdowns/lookups (currency, cost center, employees, projects,
vendors, etc.). It is **not** an endpoint itself — each feature's metadata
endpoint (e.g. `GET /api/.../metadata/`) instantiates it, calls one or more
`add_*` methods depending on which flag query params are `true`, and returns
`builder.build()`.

This doc tells UI developers, for each piece of metadata: which flag turns it
on, which query params are required, and which are optional (search /
pagination), so you know what to send when a given endpoint's metadata is
built with `MetadataBuilder`.

> Whether a given method is wired into a given endpoint depends on that
> endpoint's own code (it decides which flags it reads). Check the endpoint's
> `utils()`/`metadata()` method to confirm which flags it supports — but if a
> flag is supported, the query params documented below are exactly what that
> method consumes.

## Common conventions (apply to every `add_*` list method)

Every `add_*` method except `add_choices`/`add_content_type`'s base case
ultimately calls `add_queryset`, so the response and pagination shape is
identical everywhere:

```json
{
  "<key>": {
    "count": 42,
    "next": "https://host/path/?<key>_page=2&...",
    "results": [ { /* only the documented fields */ } ]
  }
}
```

- **Pagination**: page size is fixed at **20** and is not configurable via
  query params. Send `<key>_page=<n>` (1-based) to get subsequent pages,
  where `<key>` is the response key listed in the table below (e.g.
  `currency_page=2`). Invalid/missing values default to page 1. Use the
  `next` URL returned in the response instead of building it yourself.
- **Search**: each method has its own dedicated search query param (listed
  below). It does a case-insensitive `icontains` OR-match across the fields
  named "search fields". Omit it to get unfiltered (paginated) results.
- **Scoping**: most methods require `company_id` (company-scoped data) or
  `project_code` (project-scoped data) as a query param. If missing, the
  backend raises a validation error — always send the relevant one.
- **Static/simple lookups**: `add_choices` and `add_serializer` are not
  paginated — they return the full list/dict directly under `key`. They're
  used internally by feature code (e.g. status choices, company list) rather
  than exposed as their own flag per se; check the specific endpoint.

## Prerequisite query params

| Requirement | Query param | Notes |
|---|---|---|
| `require_company()` | `company_id` | Required by any method that filters by company. |
| `require_project()` | `project_code` | Required by any method that filters by project. |

---

## Lookup methods

| Method | Query Param (default) | Required query params | Optional query params | Fields returned |
|---|---|---|---|---|
| `add_currency` | `currency` | `company_id` | `currenct_search` *(sic — typo in backend param name)*, `currency_page` | `id`, `code`, `symbol`, `name` |
| `add_cost_center` | `cost_center` | `company_id` | `cost_center_search`, `cost_center_page` | `id`, `cost_center_name` |
| `add_employees` | `employees` | `company_id` | `employee_search`, `employees_page` | `employee_id`, `employee_full_name` |
| `add_employees_location_specific` | `employees` | `location_id` | `employee_search`, `employees_page` | `employee_id`, `employee_full_name` |
| `add_portfolios` | `portfolios` | `company_id` | `portfolio_search`, `portfolios_page` | `id`, `name`, `code` |
| `add_project_types` | `project_types` | `company_id` | `project_types_search`, `project_types_page` | `id`, `type_name` (ordered by `type_name`) |
| `add_location` | `location` | `company_id` | `location_search`, `location_page` | `id`, `location_name` |
| `add_projects` | `projects` | `company_id` | `project_search`, `projects_page` | `project_code`, `project_name` |
| `add_boq_lines` | `boq_line` | `project_code` | `boq_line_search`, `boq_line_page` | `id`, `code`, `item_name` |
| `add_item` | `key` *(sic — response key literally `"key"`, not `"item"`)* | `company_id` | `item_search`,`sub_category_id`, `key_page` | `id`, `sku`, `name` |
| `add_project_works` | `project_works` | `project_code` | `project_work_search`, `project_works_page` | `project_work_id`, `project_work_name` |
| `add_work_breakdown` | `work_breakdown` | `project_code` | `work_breakdown_search`, `work_breakdown_page` | `id`, `code`, `name` |
| `add_work_breakdown_hierarchy` | `work_breakdown` | `project_code` | `work_breakdown_search`, `work_breakdown_page`,`parent_id` | `id`, `code`, `name` |
| `add_unit_of_measure` | `uom` | `company_id` | `uom_search`, `uom_page` | `id`, `symbol`, `name` |
| `add_measurement` | `measurement` | `company_id` | `contract_id` (filters to that contract's project), `measurement_search`, `measurement_page` | `id`, `measurement_no`, `measured_value` |
| `add_project_categories` | `project_categories` | `company_id` | `category_search`, `project_categories_page` | `id`, `name`, `code` |
| `add_planning_template` | `planning_template` | `company_id` | `planning_template_search`, `planning_template_page` | `id`, `name` |
| `add_schedule` | `schedule` | `project_code` | `schedule_search`, `schedule_page` | `id`, `title` |
| `add_scehdule_task` *(sic — typo in method name)* | `schedule_task` | `schedule_id` | `schedule_task_search`, `schedule_task_page` | `id`, `task_name`, `wbs_code` |
| `add_work_order` | `work_order` | `project_code` | `subcontractor_package_id` (filters to that package), `work_order_search`, `work_order_page` | `id`, `wo_no` |
| `add_planning_template_item` | `planning_template_item` | `planning_template_id` | `planning_template_item_search`, `planning_template_item_page` | `id`, `name` |
| `add_contract` | `contract` | `company_id` | `contract_search`, `contract_page` | `id`, `contract_no`, `title` |
| `add_receipt` | `receipt` | `company_id` | `receipt_search`, `receipt_page` | `id`, `receipt_no` |
| `add_journal_entry` | `journal_entry` | `company_id` | `journal_entry_search`, `journal_entry_page` | `id`, `doc_no` |
| `add_bank_account` | `bank_account` | `company_id` | `bank_account_search`, `bank_account_page` | `id`, `account_number`, `account_name` |
| `add_payment` | `payment` | `company_id` | `payment_search`, `payment_page` | `id`, `payment_no` |
| `add_account` | `account` | `company_id` | `account_search`, `account_page` | `id`, `code`, `name` — see note below |
| `add_subsidiary_entity` | `subsidiary_entity` | `company_id` | `subsidiary_entity_search`, `subsidiary_entity_page` | `id`, `code`, `display_name` |
| `add_subcontractor_package` | `subcontractor_package` | `project_code` | `subcontractor_package_search`, `subcontractor_package_page` | `id`, `package_no`, `title` |
| `add_vendor` | `vendor` | `company_id` | `vendor_search`, `vendor_page` | `id`, `vendor_code` |
| `add_team` | `team` | `company_id` | `team_search`, `team_page` | `id`, `code`, `name` |
| `add_wip_relief_document` | `wip_relief_document` | `project_code` | `wip_relief_document_search`, `wip_relief_document_page` | `id`, `relief_no` — **currently broken on the backend** (queryset call is invalid); report a 500 if you hit this rather than assuming a client-side issue |
| `add_scope_change_request` | `scope_change_request` | `project_code` | `scope_change_request_search`, `scope_change_request_page` | `id`, `cr_number`, `title` |
| `add_resource` | `resource` | `company_id` | `resource_search`, `resource_page` | `id`, `code`, `name` |
| `add_materia_issue` *(sic — typo in method name)* | `material_issue` | `company_id` | `material_issue_search`, `material_issue_page` | `id`, `issue_no` |
| `add_item_category` | `item_category` | `company_id` | `item_category_search`, `item_category_page` | `id`, `code`, `name` |
| `add_content_type` | `content_type` | none | `model_name` (exact match filter), `content_type_search`, `content_type_page` | `id`, `model` |

**Note on `add_account`**: results depend on the company's `CompanyAccountingConfig.coa_type`.
- `SINGLE` → only accounts with `coa_entity_type=''`.
- `MULTIPLE` → all accounts for the company.
- Any other/missing config → empty result set. If the company has no
  `CompanyAccountingConfig` row at all, this endpoint will error rather than
  return an empty list — make sure the company is fully onboarded before
  calling it.

---

## Example

Request currency and cost center metadata for a company, page 2 of currency,
filtered by "USD":

```
GET /api/<feature>/metadata/?company_id=12&currency=true&cost_center=true&currenct_search=USD&currency_page=2
```

Response:

```json
{
  "currency": {
    "count": 25,
    "next": "https://host/api/<feature>/metadata/?company_id=12&currency=true&cost_center=true&currenct_search=USD&currency_page=3",
    "results": [
      { "id": 21, "code": "USD", "symbol": "$", "name": "US Dollar" }
    ]
  },
  "cost_center": {
    "count": 5,
    "next": null,
    "results": [
      { "id": 1, "cost_center_name": "Head Office" }
    ]
  }
}
```
