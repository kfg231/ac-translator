"""資格情報の削除は、実物を使わず偽の win32cred で確認する。"""

from win32ctypes.pywin32 import win32cred

from ac_translator.settings import delete_all_api_keys


def test_delete_all_api_keys_only_ours(monkeypatch):
    generic = win32cred.CRED_TYPE_GENERIC
    names = ["ACTranslator", "openai:https://a/v1@ACTranslator", "OtherApp", "ACTranslatorX", "x@OtherACTranslator"]
    deleted = []
    monkeypatch.setattr(win32cred, "CredEnumerate", lambda f, flags: [{"TargetName": n, "Type": generic} for n in names])
    monkeypatch.setattr(win32cred, "CredDelete", lambda target, kind: deleted.append(target))
    assert delete_all_api_keys() == 2
    assert deleted == names[:2]
