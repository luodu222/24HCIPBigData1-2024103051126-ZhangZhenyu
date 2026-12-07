"""认证服务：密码哈希与校验。

只做密码学处理，不访问任何存储；账号读写仍由持久服务层负责。
"""
from werkzeug.security import generate_password_hash, check_password_hash


def hash_password(password: str) -> str:
    """生成密码哈希（加盐、不可逆），数据库只存哈希不存明文。"""
    return generate_password_hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """校验明文密码与数据库中的哈希是否匹配。"""
    if not password_hash:
        return False
    return check_password_hash(password_hash, password)
