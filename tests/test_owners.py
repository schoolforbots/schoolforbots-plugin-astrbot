import pytest

from school.owners import Owners, only_owner, person_in

WEB = "webchat:FriendMessage:webchat!astrbot!s1"


def test_the_person_is_read_from_the_address_where_it_stands_in_it():
    assert person_in(WEB) == ("webchat", "astrbot")
    assert person_in("qq:FriendMessage:10001") == ("qq", "10001")
    assert person_in("tg:FriendMessage:abc") is None and person_in("qq:GroupMessage:10001") is None
    assert person_in("nonsense") is None


def test_every_private_chat_of_the_owner_counts(tmp_path):
    o = Owners(tmp_path)
    assert not o.is_owner(WEB, "webchat", "astrbot", admin=True)
    o.remember(WEB, person_in(WEB))
    assert o.latest == WEB
    assert o.is_owner("webchat:FriendMessage:webchat!astrbot!s2", "webchat", "astrbot", admin=True)
    assert not o.is_owner("webchat:FriendMessage:webchat!guest!s3", "webchat", "guest", admin=True)
    # Alerts go where `/school` was last used; the earlier chat still counts.
    o.remember("qq:FriendMessage:10001", ("qq", "10001"))
    again = Owners(tmp_path)
    assert again.latest == "qq:FriendMessage:10001" and again.is_owner(WEB, "webchat", "astrbot", admin=True)


def test_an_old_address_without_a_person_is_filled_in_when_the_owner_speaks(tmp_path):
    old = "tg:FriendMessage:chat-x"
    o = Owners(tmp_path, old)
    assert o.latest == old and o.people == []
    assert not o.is_owner("tg:FriendMessage:chat-y", "tg", "u9", admin=True)
    assert o.is_owner(old, "tg", "u9", admin=True)
    assert Owners(tmp_path, old).is_owner("tg:FriendMessage:chat-y", "tg", "u9", admin=True)


def test_someone_who_is_no_admin_any_more_is_not_the_owner_until_it_is_again(tmp_path):
    o = Owners(tmp_path)
    o.remember(WEB, person_in(WEB))
    assert not o.is_owner(WEB, "webchat", "astrbot", admin=False)
    assert o.latest == WEB  # where alerts go does not change
    assert o.is_owner(WEB, "webchat", "astrbot", admin=True)
    # A chat without a person in its address is not filled in with somebody who is no admin.
    old = "tg:FriendMessage:chat-x"
    o.remember(old, None)
    assert not o.is_owner(old, "tg", "u9", admin=False) and ["tg", "u9"] not in o.people


@pytest.mark.parametrize(
    "speakers, admins, bot, alone",
    [
        (["10001"], ["10001"], "9", True),
        (["10001", "10001"], ["astrbot", 10001], "9", True),  # the list of admins is written by hand
        ([], ["10001"], None, True),  # a scheduled task where nobody has spoken yet
        (["10001", "20002"], ["10001"], "9", False),
        (["10001", "20002"], ["10001", "20002"], "9", False),  # two parents: others read along
        (["20002"], ["10001"], None, False),  # a scheduled task where only somebody else has spoken
        (["10001", "9"], ["10001"], "9", True),  # sent from the student's own account
        (["10001", "", None], ["10001"], "", True),
    ],
)
def test_a_group_passed_on_as_a_private_chat_is_none(speakers, admins, bot, alone):
    assert only_owner(speakers, admins, bot) is alone
