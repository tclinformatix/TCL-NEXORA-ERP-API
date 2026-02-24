from rest_framework.pagination import PageNumberPagination
import math

class JournalEntryPagination(PageNumberPagination):
    page_size = 20

    def get_paginated_response(self, data):
        total_pages = math.ceil(self.page.paginator.count / self.page_size)

        return {
                'count': self.page.paginator.count,
                'total_pages': total_pages,
                'current_page': self.page.number,
                'next': self.get_next_link(),
                'previous': self.get_previous_link(),
                'results': data
            }