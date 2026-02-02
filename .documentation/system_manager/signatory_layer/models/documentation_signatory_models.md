

# ERPSignatoryEngine Model

- company: The company for which this engine is
- location: Not mndatory, but based on the location the signatory people and managers   are assigned if location is set.
- task_content_type: The model for which this signtory engine is used for.
- name: (Optional) name of the engine
- description: (Optional) description of the engine
- is_active: Boolean to activate/deactivate an engine

- allow_time_limit: If True then all signatories/all roles get specific time to change their decision once approved. (But if immedaite next layer approves/rejects then can't change decision. If highest layer approves/rejects then won't be able to change decision after time elapses.)
- time_limit: The time limit for the above condition.

- allow_project_manager_first_signatory: Whether project manager should be included before signatory layer

- allow_roles_to_override: Whether signatories/roles/managers can override previous/lower signatories which are in 'Pending' status for them to approve/reject theirs.

- allow_project_manager_override: Whether roles like project manager can override.


# ERPSignatoryLayer Model
This model only stores signatories from layer 1. Doesn't store Project Manager or so.

- engine: The signatory engine for which this signatory engine is.
- layer_number: The layer number. Layer numbers must in sequential order starting from 1 which has been restricted.
- signatories: The signatories (like employee with ID: TCL10105, TCL10104, TCL10097) who are assigned to this layer having layer number 1 (for instance). Multiple people are assinged to same layer so when it's their turn to approve/reject, all people in this layer would be notified. And, if any one approves others gets auto approve. Like if TCL10104 approves the for TCL10105 and TCL10097 gets auto approved. But, if anyone rejects then his status gets rejected, but other's remains pending.
- can_override: Whether this layer can override previous/lower latyer approvals which are Pending.


# ERPSignatoryApproval

- task_content_type: The task/model for which this signatory approval is for.
- task_object_id: The object ID of the model.
- task: Stores the generic foregin key pair.

- layer: Link to which approval layer it is in the ERPSignatoryLayer
- role_type: Role Type of the approval, whether Signatory OR Project Manager
- role_approvers: The role approver who is responsible to approve this layer. So we know in ERPSignatoryLayer one layer can have multiple people. So for each people (TCL10104,TCL10105,TCL10097) a ERPSignatoryApproval is created so that if anyone approves, his status turns to approve and others also approved but with a comment 'Auto-Approved'. And if anyone rejects his status gets rejected but other's status remains 'Pending'. But main status gets rejected.
- sequence: The approval sequence. If project manager first signatory is True the they get sequence of 1 and then signatories get 2,3,4 and so on.

- status: The current status of the current ERPSignatoryApproval layer
- comments: Comments given by the approve/rejector.
- action_by: Who approved it. (Since some signatory/Role do can override lower layers)
- action_at: When it was approved/rejected.
- meta_data: Stores data in JSON format. Stores history of approvals/rejectors

This model has methods to approve/reject/override approve/ override reject
override approve/override reject: This two method is used to override a completely approved/rejected layers. Like all members approved but using this method can Reject later. OR one layer rejected so main status also gets rejected but override approve allows the entire approval to be approved again.

Override approve/ Override Reject can only be used by highest Sequence layer people only. Default highest layer can override/edit. But, if time settings is enabled from the engine then has time limit restrictions.