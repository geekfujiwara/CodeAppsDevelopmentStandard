"""Handle Teams group and channel messages only when the agent is actually mentioned."""


def should_handle_teams_message(activity) -> bool:
    if not str(getattr(activity, "channel_id", "") or "").casefold().startswith("msteams"):
        return True
    conversation = getattr(activity, "conversation", None)
    conversation_type = str(getattr(conversation, "conversation_type", "") or "").casefold()
    if conversation_type in {"personal", "oneonone"} and not getattr(conversation, "is_group", False):
        return True
    recipient = getattr(activity, "recipient", None)
    recipient_ids = {
        str(value).casefold() for value in (
            getattr(recipient, "id", None),
            getattr(recipient, "aad_object_id", None),
            getattr(recipient, "agentic_app_id", None),
            getattr(recipient, "agentic_user_id", None),
        ) if value
    }
    if not recipient_ids:
        return False
    for entity in getattr(activity, "entities", None) or []:
        entity_type = entity.get("type") if isinstance(entity, dict) else getattr(entity, "type", None)
        if str(getattr(entity_type, "value", entity_type) or "").casefold() != "mention":
            continue
        mentioned = entity.get("mentioned") if isinstance(entity, dict) else getattr(entity, "mentioned", None)
        mention_id = mentioned.get("id") if isinstance(mentioned, dict) else getattr(mentioned, "id", None)
        if mention_id and str(mention_id).casefold() in recipient_ids:
            return True
    return False
