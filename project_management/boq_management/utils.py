def generate_boq_header_code(boq_header_instance):
    """
    Generate BOQ Header code: BOQH-{YYMM}-{seq:04d}, e.g. BOQH-2512-0001.

    A collision on that base (two headers computing the same monthly sequence
    number) appends `-{n}` — BOQH-2512-0001-1, -2, ... — rather than the
    double-hyphen `BOQH-2512-0001--1` the previous implementation produced.

    Args:
        boq_header_instance: BOQHeader model instance

    Returns:
        str: Generated unique BOQ Header code
    """
    from django.db import transaction
    from django.utils import timezone
    from django.apps import apps

    # Get the BOQHeader model (avoid circular import)
    BOQHeader = apps.get_model('boq_management', 'BOQHeader')  # Update app name

    # Get created_at or use current time
    created_at = boq_header_instance.created_at if boq_header_instance.created_at else timezone.now()

    # Format: YYMM (e.g., 2512 for December 2025, 2601 for January 2026)
    year = created_at.strftime('%y')   # 25 for 2025
    month = created_at.strftime('%m')  # 01-12
    year_month = f"{year}{month}"

    # Find the next sequential number for this year-month combination
    code_prefix = f"BOQH-{year_month}-"

    # Locked for the same reason as project_management.utils.generate_project_code
    # — see there. Must run inside the transaction that performs the INSERT;
    # BOQHeader.save() wraps its whole body in transaction.atomic().
    with transaction.atomic():
        existing_codes = (
            BOQHeader.objects.select_for_update()
            .filter(code__startswith=code_prefix)
            .values_list('code', flat=True)
        )

        # Extract sequence numbers from existing codes: BOQH-YYMM-XXXX[-n]
        sequence_numbers = []
        for code in existing_codes:
            try:
                seq_str = code[len(code_prefix):].split('-')[0]
                if seq_str.isdigit():
                    sequence_numbers.append(int(seq_str))
            except (IndexError, ValueError):
                continue

        next_sequence = max(sequence_numbers) + 1 if sequence_numbers else 1
        base_code = f"BOQH-{year_month}-{next_sequence:04d}"

        existing_full_codes = set(existing_codes)
        boq_code = base_code
        increment = 0
        while boq_code in existing_full_codes:
            increment += 1
            boq_code = f"{base_code}-{increment}"

    return boq_code