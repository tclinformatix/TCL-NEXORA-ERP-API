from .csv_builder import build_csv_template
from .json_builder import build_json_template
from .xlsx_builder import build_xlsx_template

__all__ = ['build_csv_template', 'build_json_template', 'build_xlsx_template']


def build_template(spec, ctx, upload_format):
    """Dispatch to the builder for a format. Returns (bytes, extension)."""
    from ..constants import UploadFormat

    fmt = str(upload_format)
    if fmt == UploadFormat.XLSX.value:
        return build_xlsx_template(spec, ctx), 'xlsx'
    if fmt == UploadFormat.CSV.value:
        return build_csv_template(spec, ctx), 'zip'
    if fmt == UploadFormat.JSON.value:
        return build_json_template(spec, ctx), 'json'
    raise ValueError(f'Unsupported template format: {upload_format!r}')
