

@rule(
    applies_to="post",
    max_blocks=2,
    statement="Read your waiting messages before you post again.",
    message="You have {unread} unread message(s). Read them before you post.",
)
def read_before_post(event, view):
    return view.unread == 0
