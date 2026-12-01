def get_axes_username(request, credentials):
    """Use the submitted account identifier for both site and Django logins."""
    username = credentials.get("phone") or credentials.get("username")
    if username:
        return str(username).strip()

    if request is None:
        return ""

    post_data = getattr(request, "POST", {})
    return (post_data.get("phone") or post_data.get("username") or "").strip()
