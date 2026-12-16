"""Who may do what to a part. Used both to enforce the rules and to report them.

Lifecycle locks (released specifications, CAD mappings, BOMs and files) are separate
and apply to every role except super administrators; the action handlers enforce
those with their own messages (see unlocked()).
"""

SUPER = 'superadmin'
ADMINS = (SUPER, 'admin')
STAFF = (*ADMINS, 'editor')

# What each role may do, for /api/me. Mirrors allowed() below.
PERMISSIONS = {
    'superadmin': {
        'create_parts': True,
        'change_parts': 'all',
        'change_released_parts': True,
        'change_released_cad_details': True,
        'change_lifecycle': True,
        'adjust_stock': True,
        'change_suppliers': 'all',
        'attach_files': 'all',
        'delete_attachments': 'all',
        'restore_attachments': 'all',
        'change_images': 'all',
        'change_released_notes': True,
        'delete_drafts': 'all',
        'open_drafts_to_drafters': True,
        'admin': True,
    },
    'admin': {
        'create_parts': True,
        'change_parts': 'all',
        'change_released_parts': False,
        'change_released_cad_details': True,
        'change_lifecycle': True,
        'adjust_stock': True,
        'change_suppliers': 'all',
        'attach_files': 'all_drafts',
        'delete_attachments': 'all_drafts',
        'restore_attachments': 'all_drafts',
        'change_images': 'all',
        'change_released_notes': True,
        'delete_drafts': 'all',
        'open_drafts_to_drafters': True,
        'admin': True,
    },
    'editor': {
        'create_parts': True,
        'change_parts': 'all',
        'change_released_parts': False,
        'change_released_cad_details': True,
        'change_lifecycle': True,
        'adjust_stock': True,
        'change_suppliers': 'all',
        'attach_files': 'all_drafts',
        'delete_attachments': 'all_drafts',
        'restore_attachments': False,
        'change_images': 'all',
        'change_released_notes': True,
        'delete_drafts': 'all',
        'open_drafts_to_drafters': True,
        'admin': False,
    },
    'drafter': {
        'create_parts': True,
        'change_parts': 'own_or_open_drafts',
        'change_released_parts': False,
        'change_released_cad_details': False,
        'change_lifecycle': False,
        'adjust_stock': False,
        'change_suppliers': 'own_or_open_drafts',
        'attach_files': 'own_or_open_drafts',
        'delete_attachments': 'own_or_open_drafts',
        'restore_attachments': False,
        'change_images': 'own_or_open_drafts',
        'change_released_notes': False,
        'delete_drafts': 'own',
        'open_drafts_to_drafters': False,
        'admin': False,
    },
    'viewer': {
        'create_parts': False,
        'change_parts': 'none',
        'change_released_parts': False,
        'change_released_cad_details': False,
        'change_lifecycle': False,
        'adjust_stock': False,
        'change_suppliers': 'none',
        'attach_files': 'none',
        'delete_attachments': 'none',
        'restore_attachments': False,
        'change_images': 'none',
        'change_released_notes': False,
        'delete_drafts': 'none',
        'open_drafts_to_drafters': False,
        'admin': False,
    },
}


def is_admin(user):
    return bool(user) and user['role'] in ADMINS


def unlocked(user, part):
    """True if `part` may be changed as if it were a draft: it is one, or `user` is a
    super administrator, who may change parts in any lifecycle state. Their changes
    are logged like any other."""
    return part['lifecycle'] == 'draft' or bool(user and user['role'] == SUPER)


def allowed(user, part):
    """What `user` may do to `part` right now, as {permission: bool}.

    A drafter works on a draft it created, or a draft an editor or administrator
    has opened to drafters (agent_edit). Everything else it may only read and copy
    (new revision, duplicate). Files, like the specification, are locked on release.
    A super administrator may do everything, whatever the lifecycle state.
    """
    role = user['role']
    staff = role in STAFF
    draft = unlocked(user, part)
    own = part['created_by'] == user['id']
    workable = staff or (role == 'drafter' and draft and (own or bool(part['agent_edit'])))
    return {
        'edit': draft and workable,
        # Value, datasheet, simulation, preferred and enabled of existing CAD mappings
        # (cad.RELEASED_EDITABLE): like 'edit' on drafts, and still open to staff after release.
        'cad_details': (draft and workable) or staff,
        'suppliers': workable,
        'stock': staff,
        'attach': draft and workable,
        'delete_attachments': draft and workable,
        'restore_attachments': draft and role in ADMINS,
        # Preview images do not change what is built, so they stay open after release.
        'images': workable,
        # Notes do not change what is built either, so staff can still edit them after release.
        'notes': workable,
        'lifecycle': staff,
        'share': staff and draft,
        'delete': draft and (staff or (role == 'drafter' and own)),
        'revise': role != 'viewer',
    }


# Permissions whose only lifecycle condition is "draft": when that is what fails,
# the action handler reports the lock itself (for example "Create a new revision").
HANDLER_LOCKS = ('edit', 'share', 'delete', 'attach', 'delete_attachments', 'restore_attachments')

DENIED = {
    'edit': 'Drafters can only change their own drafts, or drafts opened to drafters.',
    'cad_details': 'Only editors and administrators can change CAD mappings on released parts.',
    'suppliers': 'Drafters can only change suppliers on their own drafts, or drafts opened to drafters.',
    'stock': 'Only editors and administrators can adjust stock.',
    'attach': 'Drafters can only attach files to their own drafts, or drafts opened to drafters.',
    'delete_attachments': 'Drafters can only delete files from their own drafts, or drafts opened to drafters.',
    'restore_attachments': 'Only administrators can restore deleted files.',
    'images': 'Drafters can only change images on their own drafts, or drafts opened to drafters.',
    'notes': 'Drafters can only change notes on their own drafts, or drafts opened to drafters.',
    'lifecycle': 'Only editors and administrators can release or obsolete parts.',
    'share': 'Only editors and administrators can open a draft to drafters.',
    'delete': 'Drafters can only delete drafts they created.',
    'revise': 'Read-only account.',
}


def require(c, user, part_id, permission):
    """Raise PermissionError unless `user` has `permission` on the part."""
    if user is None:
        return
    part = (
        part_id is not None
        and c.execute('SELECT * FROM parts WHERE id=?', (int(part_id),)).fetchone()
    )
    if not part:
        return  # The handler reports that the part (or its BOM, file…) was not found.
    if allowed(user, part)[permission]:
        return
    if permission in HANDLER_LOCKS and not unlocked(user, part):
        return
    raise PermissionError(DENIED[permission])
