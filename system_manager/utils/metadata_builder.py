# utils/metadata.py

from django.db.models import Q

class MetadataBuilder:

    def __init__(self):
        self.data = {}

    def add_choices(self, key, choices):
        self.data[key] = dict(choices)

    def add_serializer(self, key, queryset, serializer):
        self.data[key] = serializer(queryset, many=True).data

    def add_queryset(
        self,
        key,
        queryset,
        values,
        search=None,
        search_fields=None,
        limit=20,
    ):
        if search and search_fields:
            q = Q()
            for field in search_fields:
                q |= Q(**{f"{field}__icontains": search})
            queryset = queryset.filter(q)

        self.data[key] = list(queryset.values(*values)[:limit])

    def build(self):
        return self.data