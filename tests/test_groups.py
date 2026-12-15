import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

import app.models
from app.api.groups import delete_group, leave_group
from app.models.base import Base
from app.models.group import Group, GroupMembership, GroupMessage
from app.models.invitation import Notification
from app.models.user import User
from app.schemas.group import GroupLeaveRequest


def make_db() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def make_group(db: Session, member_ids: tuple[str, ...] = ()) -> tuple[Group, User]:
    creator = User(id="creator", username="creator")
    members = [User(id=member_id, username=member_id) for member_id in member_ids]
    group = Group(id="group-1", name="Study group", creator_id=creator.id)
    db.add_all([creator, *members, group])
    db.flush()
    db.add(
        GroupMembership(group_id=group.id, user_id=creator.id, status="ACTIVE")
    )
    db.add_all(
        GroupMembership(group_id=group.id, user_id=member.id, status="ACTIVE")
        for member in members
    )
    db.commit()
    return group, creator


def test_creator_leaving_as_sole_active_member_deletes_group_data():
    db = make_db()
    group, creator = make_group(db)
    pending_user = User(id="pending-user", username="pending-user")
    db.add(pending_user)
    db.flush()
    db.add(GroupMembership(group_id=group.id, user_id=pending_user.id, status="PENDING"))
    db.add(GroupMessage(group_id=group.id, author_id=creator.id, body="Hello"))
    db.add(
        Notification(
            user_id=creator.id,
            notification_type="GROUP_MESSAGE",
            title="New message",
            body="Hello",
            group_id=group.id,
        )
    )
    db.commit()

    leave_group(group.id, db=db, current_user=creator)

    assert db.get(Group, group.id) is None
    assert db.scalar(select(func.count()).select_from(GroupMembership)) == 0
    assert db.scalar(select(func.count()).select_from(GroupMessage)) == 0
    assert db.scalar(select(func.count()).select_from(Notification)) == 0


def test_creator_with_other_active_members_must_choose_new_creator():
    db = make_db()
    group, creator = make_group(db, ("member-1",))

    with pytest.raises(HTTPException) as error:
        leave_group(group.id, db=db, current_user=creator)

    assert error.value.status_code == 400
    assert db.get(Group, group.id).creator_id == creator.id
    assert db.scalar(
        select(func.count()).select_from(GroupMembership).where(
            GroupMembership.group_id == group.id,
            GroupMembership.user_id == creator.id,
        )
    ) == 1


def test_creator_can_transfer_ownership_and_leave_atomically():
    db = make_db()
    group, creator = make_group(db, ("member-1",))

    leave_group(
        group.id,
        payload=GroupLeaveRequest(new_creator_id="member-1"),
        db=db,
        current_user=creator,
    )

    db.refresh(group)
    assert group.creator_id == "member-1"
    assert db.scalar(
        select(func.count()).select_from(GroupMembership).where(
            GroupMembership.group_id == group.id,
            GroupMembership.user_id == creator.id,
        )
    ) == 0
    assert db.scalar(
        select(func.count()).select_from(GroupMembership).where(
            GroupMembership.group_id == group.id,
            GroupMembership.user_id == "member-1",
            GroupMembership.status == "ACTIVE",
        )
    ) == 1


def test_only_creator_can_delete_group():
    db = make_db()
    group, creator = make_group(db, ("member-1",))
    member = db.get(User, "member-1")

    with pytest.raises(HTTPException) as error:
        delete_group(group.id, db=db, current_user=member)

    assert error.value.status_code == 403
    assert db.get(Group, group.id) is not None

    delete_group(group.id, db=db, current_user=creator)

    assert db.get(Group, group.id) is None