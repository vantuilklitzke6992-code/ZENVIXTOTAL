import uuid


UPLOAD_SIGNATURES = {
    "png": (b"\x89PNG\r\n\x1a\n", "image/png"),
    "jpg": (b"\xff\xd8\xff", "image/jpeg"),
    "jpeg": (b"\xff\xd8\xff", "image/jpeg"),
    "pdf": (b"%PDF-", "application/pdf"),
}


def inspect_upload(file_storage, allowed_extensions):
    """Return randomized filename, MIME type and bytes for a valid upload."""
    if not file_storage or not file_storage.filename or "." not in file_storage.filename:
        return None

    extension = file_storage.filename.rsplit(".", 1)[1].lower()
    if extension not in allowed_extensions or extension not in UPLOAD_SIGNATURES:
        return None

    content = file_storage.stream.read()
    file_storage.stream.seek(0)
    signature, mimetype = UPLOAD_SIGNATURES[extension]
    if not content.startswith(signature):
        return None

    return f"{uuid.uuid4().hex}.{extension}", mimetype, content
