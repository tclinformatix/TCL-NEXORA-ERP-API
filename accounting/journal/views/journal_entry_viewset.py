from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from dateutil import parser as dateparser
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.system_manager_utils import SystemManager
from ..util_funcs.journal_entry_utils import JournalEntryUtils
from ...models import Journal,Currency,CompanyAccountingConfig,JournalSequence,JournalEntry,JournalLine
from ..util_funcs.journal_entry_line_utils import JournalEntryLineUtils
from audit.utils import get_model_class_history
from django.db import DatabaseError
from django.utils.timezone import now

import logging
from system_manager.utils.company_scope import scoped_get, scoped_queryset
logger=logging.getLogger(__name__)

class JournalEntryViewset(viewsets.ViewSet):

    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    @property
    def journal_entry_line_utils(self):
        return JournalEntryLineUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False,methods=['GET'],url_path='get-next-journal-doc-no',permission_classes=[IsAuthenticated])
    def get_next_journal_doc_no(self,request):
        try:
            journal_pk=request.query_params.get('journal_pk')

            if not journal_pk:
                return Response({'error':'Journal ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
 
            journal=scoped_get(request, Journal, pk=journal_pk)
            doc_no=self.journal_entry_utils.get_next_doc_no_for_journal(
                journal=journal, tx_date=request.query_params.get('tx_date'),
            )[0]
            return Response(
                doc_no,status=STATUS.HTTP_200_OK
            )
        except Journal.DoesNotExist:
            logger.error(f"Error getting journal with id {journal_pk}",exc_info=True)
            return Response(
                {'error':f"Journal with id {journal_pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error getting next doc no for journal. {message}",exc_info=True)
            return Response(
                {'error':f"Error getting next doc no with journal {journal},{message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-journal-entries', permission_classes=[IsAuthenticated])
    def fetch_journal_entries(self, request):
        """Fetch journal entries for the user's company (optionally filter by status/journal/date)"""
        try:
            data = self.journal_entry_utils.get_journal_entries()
            return Response(data, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            # Missing company_id / a company the user can't see: the caller's mistake.
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching journal entries. {message}", exc_info=True)
            return Response({'error': f"Unexpected error occurred while fetching journal entries. {message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('voucher-management', 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-journal-entry', permission_classes=[IsAuthenticated])
    def fetch_journal_entry(self, request, pk=None):
        """Fetch a journal entry"""
        try:
            data = self.journal_entry_utils.get_journal_entry(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching journal entry with pk {pk}. {message}", exc_info=True)
            return Response({'error': f"Unexpected error occurred while fetching journal entry with pk {pk}. {message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('voucher-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create-journal-entry', permission_classes=[IsAuthenticated])
    def create_draft_entry(self, request):
        """Create a DRAFT journal entry (header only)"""
        try:            
            company = self.journal_entry_utils._get_company()
            data = self.request.data.copy()
            try:
                accounting_config=CompanyAccountingConfig.objects.get(company=company)
            except CompanyAccountingConfig.DoesNotExist:
                return Response(
                    {'error':f"No accounting configuration found for company: {company.company_name}. Please defince company configuration first."},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            try:
                journal = scoped_get(request, Journal, id=data.get('journal'), company=company)
            except Journal.DoesNotExist:
                raise ValidationError("Invalid journal for this company.")

            try:
                currency = Currency.objects.get(id=accounting_config.currency.id)
            except Currency.DoesNotExist:
                raise ValidationError("Currency not found in company's accounting configuration.")
            
            # ---- date & period ----
            if not data.get('date'):
                raise ValidationError("Date is required.")
            try:
                tx_date = dateparser.parse(str(data.get('date')), fuzzy=True).date()
            except Exception:
                raise ValidationError("Invalid date format.")
            period = self.journal_entry_utils._find_period_for_date(company, tx_date, require_open=True)

            # The authoritative, unique doc_no is committed inside create_draft_entry (atomically
            # with the entry save). The get-next-journal-doc-no endpoint remains a preview hint.

            # TODO: HANDLE AUTO ASSIGNING OF COA ENTITY TO ENTRIES
            if accounting_config.coa_type=='SINGLE':
            
                # ---- header payload ----
                header_payload = {
                    'company': company.id,
                    'journal': str(journal.id),
                    'date': tx_date,
                    'period': str(period.id),
                    'currency': str(currency.id),
                    'reference': data.get('reference'),
                    'narration': data.get('narration'),
                    'coa_entity_type': '',
                    'coa_entity_id': '',
                    'reference_id': '',
                    'status': 'DRAFT',
                }
                
            elif accounting_config.coa_type=='MULTIPLE':
                # ---- header payload ----
                header_payload = {
                    'company': company.id,
                    'journal': str(journal.id),
                    'date': tx_date,
                    'period': str(period.id),
                    'currency': str(currency.id),
                    'reference': data.get('reference'),
                    'narration': data.get('narration'),
                    'coa_entity_type': data.get('coa_entity_type') or '',
                    'coa_entity_id': data.get('coa_entity_id') or '',
                    'coa_entity_name':data.get('coa_entity_name') or '',
                    'reference_id': data.get('reference_id') or '',
                    'status': 'DRAFT',
                }
            
            
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            
            created_instance = self.journal_entry_utils.create_draft_entry(header_payload=header_payload,user_data=user_data)
            return Response({'id':created_instance.get('id')}, status=STATUS.HTTP_201_CREATED)
        
        except (ValidationError, DjangoValidationError) as e:
            # Includes "no open fiscal period for this date" — the user's to fix, not a 500.
            message = flatten_error(e)
            logger.error(f"Error validating Journal Entry create request. {message}")
            return Response({'error': f"Error validating Journal Entry create request. {message}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating journal entry. {message}", exc_info=True)
            return Response({'error': f"Unexpected error occurred while creating journal entry,{message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('voucher-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-journal-entry', permission_classes=[IsAuthenticated])
    def update_journal_entry(self, request, pk):
        """Update a journal entry if it's in DRAFT status."""
        try:
            # Use select_related to optimize database queries
            journal_entry = scoped_queryset(request, JournalEntry, JournalEntry.objects.select_related(
                'company', 'journal', 'period', 'currency'
            )).get(id=pk)
            
            # Pass to utils function
            is_updated, message, data = self.journal_entry_utils.update_journal_entry(
                journal_entry=journal_entry,
                payload=request.data,
                partial=(request.method == 'PATCH')
            )
            
            if is_updated:
                return Response(
                    {'message': message, 'data': data},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except JournalEntry.DoesNotExist:
            return Response(
                {'error': f"Journal entry not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating journal entry with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error updating journal entry: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('voucher-management', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-journal-entry', permission_classes=[IsAuthenticated])
    def delete_journal_entry(self, request, pk=None):
        try:
            # Use select_related to optimize database queries
            journal_entry = scoped_queryset(request, JournalEntry, JournalEntry.objects.select_related(
                'company', 'journal', 'period', 'currency'
            )).get(id=pk)
            
            # Pass to utils function
            is_updated, message = self.journal_entry_utils.archive_journal_entry(
                entry=journal_entry,
            )
            
            if is_updated:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except JournalEntry.DoesNotExist:
            return Response(
                {'error': f"Journal entry not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleteing journal entry with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleteing journal entry: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='fetch-journal-entry-history',permission_classes=[IsAuthenticated])
    def fetch_journal_entry_history(self,request,pk):
        try:
            history = self.journal_entry_utils.get_journal_entry_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except JournalEntry.DoesNotExist:
            logger.warning(f"Journal Entry with ID {pk} does not exist.")
            return Response(
                {"error": f"Journal Entry with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal entry history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal entry history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal entry history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='fetch-journal-entry-model-history',permission_classes=[IsAuthenticated])
    def fetch_journal_entry_model_history(self,request):
        try:
            history = get_model_class_history(model_class=JournalEntry,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal entry model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal entry model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal entry model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('voucher-management', 'export')
    @action(detail=True,methods=['GET'],url_path='export-journal-entry',permission_classes=[IsAuthenticated])
    def export_journl_entry(self,request,pk=None):
        try:
            return self.journal_entry_utils.export_journal_entry(pk)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in exporting journal entry: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('voucher-management', 'excel_export')
    @action(detail=True,methods=['GET'],url_path='excel-export-journal-entry',permission_classes=[IsAuthenticated])
    def excel_export_journal_entry(self,request,pk=None):
        try:
            return self.journal_entry_utils.excel_export_journal_entry(pk)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in exporting journal entry to excel: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False, methods=['GET'], url_path='voucher-workflow-role', permission_classes=[IsAuthenticated])
    def voucher_workflow_role(self, request):
        """
        What this user may do to a voucher here.

        The voucher feature has one `submit` action covering both raising and posting, so the
        posting power is not a permission — it is being a signatory on the company's voucher
        chain. The voucher details page asks here rather than guessing, to decide whether to
        offer a direct Post.
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': 'Company ID is required'},
                                status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(
                self.journal_entry_utils.voucher_workflow_role(company_id),
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unable to resolve the voucher workflow role. {message}",
                         exc_info=True)
            return Response({'error': message},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('voucher-management', 'submit')
    @action(detail=True, methods=['POST'], url_path='post-journal-entry', permission_classes=[IsAuthenticated])
    def post_journal_entry(self, request, pk=None):
        """
        Post a SUBMITTED voucher directly, where the company has no voucher signatory chain.

        Refused outright when the voucher is in an approval queue — that queue is how it gets
        posted, and going round it would make the signatories decorative. This exists for the
        opposite case: a payroll voucher raised SUBMITTED into a company with no chain
        configured had no way to reach POSTED at all, and sat there with the month's salary
        expense outside every balance.
        """
        try:
            entry = scoped_get(request, JournalEntry, id=pk)
            ok, message = self.journal_entry_utils.post_journal_entry(entry)
            if not ok:
                return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response({'message': message}, status=STATUS.HTTP_200_OK)
        except JournalEntry.DoesNotExist:
            return Response({'error': f"Voucher with id {pk} was not found."},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unable to post voucher {pk}. {message}", exc_info=True)
            return Response({'error': message},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ########## Journal Lines #########

    # TODO: Add separate permission for journal lines instead of same voucher-management

    @require_hrm_permission('voucher-management', 'view')
    @action(detail=True,methods=['GET'],url_path='fetch-journal-lines',permission_classes=[IsAuthenticated])
    def fetch_journal_lines(self,request,pk):
        try:
            get_journal_entry=scoped_get(request, JournalEntry, id=pk)
            journal_lines,total_debit,total_credit=self.journal_entry_utils.fetch_journal_lines(entry=get_journal_entry)
            return Response(
                data=
                {
                    'journal_lines':journal_lines,
                    'total_debit':total_debit,
                    'total_credit':total_credit
                }
                ,status=STATUS.HTTP_200_OK
            )
        except JournalEntry.DoesNotExist:
            logger.error(f"Unable to fetch journal lines. Journal Entry with id: {pk} not found.",exc_info=True)
            return Response(
                {'error':f"Unable to fetch journal lines. Journal Entry with id: {pk} not found."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error occured while fetching journal lines. {message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occured while fetching journal lines. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    # TODO: Bulk upload journl line templates
    @require_hrm_permission('voucher-management', 'bulk_upload')
    @action(detail=False,methods=['GET'],url_path='download-journal-line-template',permission_classes=[IsAuthenticated])
    def download_journal_line_template(self,request):
        try:

            journal_entry_id = self.request.query_params.get('journal_entry_id',None)
            if not journal_entry_id:
                return ValidationError("Jounral Entry ID is required")
            
            return self.journal_entry_line_utils.export_bulk_upload_journal_line_template(journal_entry_id)
        
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Error downloading journal entry line bulk upload template: {message}",exc_info=True)
            return Response(
                {'error':f"Error downloading journal entry line bulk upload template: {message}"},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occured while downloading journal entry line bulk upload template: {message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occured while downloading journal entry line bulk upload template: {message}."},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'bulk_upload')
    @action(detail=False,methods=['POST'],url_path='bulk-upload-journal-line',permission_classes=[IsAuthenticated])
    def bulk_upload_jounral_line(self,request):
        try:
            is_created,message = self.journal_entry_line_utils.add_journal_lines_from_bulk_upload()
            if is_created:
                return Response({'success':message},status=STATUS.HTTP_201_CREATED)
            else:
                return Response({'error':'Could not create journal lines'},status=STATUS.HTTP_400_BAD_REQUEST)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Error validating entry: {message}",exc_info=True)
            return Response(
                {'error':f"Error validating entry: {message}"},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occured while bulk uploading journal lines: {message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occured while bulk uploading journal lines: {message}."},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'create')
    @action(detail=False, methods=['POST'], url_path='add-journal-line', permission_classes=[IsAuthenticated])
    def add_journal_line(self,request):
        try:
            entry=self.request.data.get('entry_id')
            account_id=self.request.data.get('account_id')
            cost_center_id=self.request.data.get('cost_center_id')
            description=self.request.data.get('description')
            debit=self.request.data.get('debit')
            credit=self.request.data.get('credit')
            # optional
            subsidiary_entity_id = self.request.data.get('subsidiary_entity_id')
            
            line_data=self.journal_entry_utils.add_lines_to_journal_entry(
                entry=entry,account_id=account_id,cost_center_id=cost_center_id,
                description=description,debit=debit,credit=credit,
                subsidiary_entity_id = subsidiary_entity_id
            )
            return Response(
                line_data,status=STATUS.HTTP_201_CREATED
            )
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Error validating entry: {message}",exc_info=True)
            return Response(
                {'error':f"Error validating entry: {message}"},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occured while adding lines to journal: {message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occured while adding lines to journal: {message}."},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-management', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update-journal-line', permission_classes=[IsAuthenticated])
    def update_journal_line(self, request, pk):
        """Update a journal line if the parent journal entry is in DRAFT status."""
        try:
            journal_line = scoped_queryset(request, JournalLine, JournalLine.objects.select_related('entry')).get(id=pk)
            
            # Pass raw request data to utils - let utils handle validation
            is_updated, message = self.journal_entry_utils.update_journal_lines(
                journal_line=journal_line,
                payload=request.data
            )
            
            if is_updated:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except JournalLine.DoesNotExist:
            return Response(
                {'error': f"Journal line not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating journal line with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error updating journal line: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-management', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-journal-line', permission_classes=[IsAuthenticated])
    def delete_journal_line(self, request, pk):
        """Delete a journal line if the parent journal entry is in DRAFT status."""
        try:
            # Use select_related to optimize database queries
            journal_line = scoped_queryset(request, JournalLine, JournalLine.objects.select_related('entry')).get(id=pk)
            
            # Pass to utils function
            is_deleted, message = self.journal_entry_utils.delete_journal_line(
                journal_line=journal_line
            )
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except JournalLine.DoesNotExist:
            return Response(
                {'error': f"Journal line not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting journal line with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting journal line. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-management', 'submit')
    @action(detail=True,methods=['POST'],url_path='submit-journal-entry',permission_classes=[IsAuthenticated])
    def submit_journal(self,request,pk):
        try:
            journal_entry=scoped_get(request, JournalEntry, id=pk)
            submitted,message=self.journal_entry_utils.submit_journal(entry=journal_entry)
            if submitted:
                return Response(
                    {'messsage':message},status=STATUS.HTTP_200_OK
                )
            else:
                return Response(
                    {'error':message},status=STATUS.HTTP_400_BAD_REQUEST
                )
        except JournalEntry.DoesNotExist:
            logger.error(f"Error submitting journal entry. Journal entry with {pk} was not found.",exc_info=True)
            return Response(
               {'error':f"Error submitting journal entry. Journal entry with {pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except (ValidationError, DjangoValidationError) as e:
            # e.g. an unbalanced voucher — the user's to fix, not a server fault.
            return Response(
                {'error':f"Error submitting journal. {flatten_error(e)}"},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error submitting journal. {message}",exc_info=True)
            return Response(
                {'error':f"Error submitting journal. {message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=True,methods=['GET'],url_path='can-resubmit-journal-entry',permission_classes=[IsAuthenticated])
    def can_resubmit_journal(self,request,pk):
        try:
            journal_entry=scoped_get(request, JournalEntry, id=pk)
            can_resubmit,message=self.journal_entry_utils.can_resubmit_journal(entry=journal_entry)
            if can_resubmit:
                return Response(
                    {'can_resubmit':True,'message':message},status=STATUS.HTTP_200_OK
                )
            else:
                return Response(
                    {'can_resubmit':False,'message':message},status=STATUS.HTTP_200_OK
                )
        except JournalEntry.DoesNotExist:
            logger.error(f"Error varifying if journal entry can be resubmitted. Journal entry with {pk} was not found.",exc_info=True)
            return Response(
               {'error':f"Error varifying if journal entry can be resubmitted. Journal entry with {pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error varifying if journal entry can be resubmitted. {message}",exc_info=True)
            return Response(
                {'error':f"Error varifying if journal entry can be resubmitted. {message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    # No module permission on top: revising is part of acting on the approval, and who may do
    # that is the signatory rule the service checks — the same gate approving itself has.
    @action(detail=True, methods=['POST'], url_path='revise', permission_classes=[IsAuthenticated])
    def revise_journal_entry(self, request, pk):
        """The pending signatory corrects a submitted voucher before approving it."""
        from ..util_funcs.voucher_revision import VoucherRevisionService
        try:
            journal_entry = scoped_get(request, JournalEntry, id=pk)
            result = VoucherRevisionService(request).revise(
                journal_entry,
                header=request.data.get('header') or {},
                lines=request.data.get('lines') or [],
                reason=request.data.get('reason', ''),
            )
            message = (f"Voucher {journal_entry.doc_no} was revised. Approval starts again from "
                       "the first layer." if result['chain_restarted']
                       else f"Voucher {journal_entry.doc_no} was revised.")
            return Response({'message': message, **result}, status=STATUS.HTTP_200_OK)
        except JournalEntry.DoesNotExist:
            return Response({'error': f"Journal entry with ID: {pk} was not found."},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, ValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error revising journal entry {pk}. {message}", exc_info=True)
            return Response({'error': f"Error revising voucher. {message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('voucher-management', 'resubmit')
    @action(detail=True,methods=['POST'],url_path='resubmit-journal-entry',permission_classes=[IsAuthenticated])
    def resubmit_journal(self,request,pk):
        try:
            journal_entry=scoped_get(request, JournalEntry, id=pk)
            resubmitted,message=self.journal_entry_utils.resubmit_journal(entry=journal_entry)
            if resubmitted:
                return Response(
                    {'message':message},status=STATUS.HTTP_200_OK
                )
            else:
                return Response(
                    {'error':message},status=STATUS.HTTP_400_BAD_REQUEST
                )
        except JournalEntry.DoesNotExist:
            logger.error(f"Error resubmitting journal entry. Journal entry with {pk} was not found.",exc_info=True)
            return Response(
               {'error':f"Error resubmitting journal entry. Journal entry with {pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error resubmitting journal. {message}",exc_info=True)
            return Response(
                {'error':f"Error resubmitting journal. {message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'update')
    @action(detail=True,methods=['PATCH'],url_path='reverse-journal-entry',permission_classes=[IsAuthenticated])
    def reverse_journal_entry(self,request,pk):
        try:
            journal_entry=scoped_get(request, JournalEntry, id=pk)
            is_reversed,message=self.journal_entry_utils.reverse_journal_entry(entry=journal_entry)
            if is_reversed:
                return Response(
                    {
                        'message':message
                    },status=STATUS.HTTP_200_OK
                )
            else:
                return Response(
                    {
                        'message':message
                    },status=STATUS.HTTP_400_BAD_REQUEST
                )
                
        except JournalEntry.DoesNotExist:
            return Response(
                {'error':f"Journal entry with ID: {pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error reversing Journal with ID: {pk}.\n{message}",exc_info=True)
            return Response(
                {'error':f"Error reversing journal. {message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-management', 'update')
    @action(detail=True,methods=['PATCH'],url_path='archive-journal-entry',permission_classes=[IsAuthenticated])
    def archive_journal_entry(self,request,pk):
        try:
            journal_entry=scoped_get(request, JournalEntry, id=pk)
            is_archived,message=self.journal_entry_utils.archive_journal_entry(entry=journal_entry)
            if is_archived:
                return Response(
                    {
                        'message':message
                    },status=STATUS.HTTP_200_OK
                )
            else:
                return Response(
                    {
                        'message':message
                    },status=STATUS.HTTP_400_BAD_REQUEST
                )
                
        except JournalEntry.DoesNotExist:
            return Response(
                {'error':f"Journal entry with ID: {pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error archiving Journal with ID: {pk}.\n{message}",exc_info=True)
            return Response(
                {'error':f"Error archiving journal. {message}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='fetch-journal-line-history',permission_classes=[IsAuthenticated])
    def fetch_journal_line_history(self,request,pk):
        try:
            history = self.journal_entry_line_utils.get_journal_line_history(pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except JournalLine.DoesNotExist:
            logger.warning(f"Journal Line with ID {pk} does not exist.")
            return Response(
                {"error": f"Journal Line with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal lines history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal lines history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal lines history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-management', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='fetch-journal-line-model-history',permission_classes=[IsAuthenticated])
    def fetch_journal_line_model_history(self,request):
        try:
            history = get_model_class_history(model_class=JournalLine,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal line model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal line model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal line model history: {str(e)}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
            
            
