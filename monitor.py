def merge_record_list(existing, incoming, matcher, normalizer):
    output = []

    def add_or_merge(item):
        if not isinstance(item, dict):
            return

        new_record = normalizer(item)

        matched_index = None

        for index, old_record in enumerate(output):
            if matcher(old_record, new_record):
                matched_index = index
                break

        if matched_index is None:
            output.append(new_record)
        else:
            output[matched_index] = merge_fields(
                output[matched_index],
                new_record,
            )

    # First deduplicate existing saved records.
    for item in existing or []:
        add_or_merge(item)

    # Then merge newly extracted records.
    for item in incoming or []:
        add_or_merge(item)

    return output
