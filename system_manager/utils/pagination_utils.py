from rest_framework.pagination import PageNumberPagination
import math

class Pagination(PageNumberPagination):
    page_size = 20

    def __init__(self,page_size = 20):
        self.page_size = page_size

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