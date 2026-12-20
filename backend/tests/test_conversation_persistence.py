import pytest
from sqlalchemy.orm import Session

from app.db import get_engine
from app.persistence.models import Conversation
from app.persistence.repositories import ConversationRepository


def test_conversations_are_private_and_survive_new_session(migrated_settings, seed):
    engine = get_engine(migrated_settings)
    with Session(engine) as session:
        conversation = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Investigation")
        session.add(conversation)
        session.flush()
        conversation_id = conversation.id
        ConversationRepository.append(session, workspace_id=seed.workspace_a, user_id=seed.alice,
                                      conversation_id=conversation_id, messages=[("user", "Question"), ("assistant", "Answer")])
        session.commit()
    with Session(engine) as session:
        messages = ConversationRepository.messages(session, workspace_id=seed.workspace_a, user_id=seed.alice,
                                                    conversation_id=conversation_id)
        assert [(m.sequence, m.content) for m in messages] == [(0, "Question"), (1, "Answer")]
        with pytest.raises(LookupError):
            ConversationRepository.messages(session, workspace_id=seed.workspace_a, user_id=seed.bob,
                                            conversation_id=conversation_id)
        with pytest.raises(LookupError):
            ConversationRepository.append(session, workspace_id=seed.workspace_b, user_id=seed.alice,
                                          conversation_id=conversation_id, messages=[("user", "no")])
