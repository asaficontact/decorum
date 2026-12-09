

@rule(
    applies_to="finalize",
    max_blocks=3,
    statement="Do not finalize before you have heard from at least three other agents.",
    message="You have heard from {peers_heard_from} agent(s). Read your messages or ask the others before finalizing.",
)
def hear_before_finalize(event, view):
    return view.peers_heard_from >= 3
