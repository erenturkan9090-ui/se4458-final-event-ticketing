"""Creates the Cognito user pool, app client, organizer group and demo users.

Usage:  python infra/create_cognito.py
Prints the pool id and client id (put them in .env).
Demo passwords are written to demo-accounts.local.txt, which is git-ignored.
Running it again reuses the existing pool.
"""
import secrets
import string

import boto3

REGION = "eu-north-1"
POOL_NAME = "event-ticketing-users"

cognito = boto3.client("cognito-idp", region_name=REGION)


def find_pool():
    for pool in cognito.list_user_pools(MaxResults=60)["UserPools"]:
        if pool["Name"] == POOL_NAME:
            return pool["Id"]
    return None


def create_pool():
    resp = cognito.create_user_pool(
        PoolName=POOL_NAME,
        UsernameAttributes=["email"],
        AutoVerifiedAttributes=["email"],
        Policies={"PasswordPolicy": {
            "MinimumLength": 8,
            "RequireUppercase": True,
            "RequireLowercase": True,
            "RequireNumbers": True,
            "RequireSymbols": False,
        }},
        Schema=[{"Name": "email", "AttributeDataType": "String", "Required": True, "Mutable": True}],
        AccountRecoverySetting={"RecoveryMechanisms": [{"Priority": 1, "Name": "verified_email"}]},
        UserPoolTier="LITE",
    )
    return resp["UserPool"]["Id"]


def get_or_create_client(pool_id):
    clients = cognito.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)["UserPoolClients"]
    for c in clients:
        if c["ClientName"] == "web":
            return c["ClientId"]
    resp = cognito.create_user_pool_client(
        UserPoolId=pool_id,
        ClientName="web",
        GenerateSecret=False,
        ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
        AccessTokenValidity=60,
        IdTokenValidity=60,
        RefreshTokenValidity=7,
        TokenValidityUnits={"AccessToken": "minutes", "IdToken": "minutes", "RefreshToken": "days"},
        PreventUserExistenceErrors="ENABLED",
    )
    return resp["UserPoolClient"]["ClientId"]


def ensure_group(pool_id, name, description):
    try:
        cognito.create_group(UserPoolId=pool_id, GroupName=name, Description=description)
    except cognito.exceptions.GroupExistsException:
        pass


def make_password():
    chars = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(chars) for _ in range(14))
        if any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def ensure_user(pool_id, email, group=None):
    password = make_password()
    try:
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
            MessageAction="SUPPRESS",
        )
    except cognito.exceptions.UsernameExistsException:
        pass
    cognito.admin_set_user_password(UserPoolId=pool_id, Username=email, Password=password, Permanent=True)
    if group:
        cognito.admin_add_user_to_group(UserPoolId=pool_id, Username=email, GroupName=group)
    return password


def main():
    pool_id = find_pool() or create_pool()
    client_id = get_or_create_client(pool_id)
    ensure_group(pool_id, "organizers", "Event organizers")

    users = [
        ("customer@demo.example.com", None),
        ("organizer@demo.example.com", "organizers"),
        ("organizer2@demo.example.com", "organizers"),
    ]
    lines = []
    for email, group in users:
        pw = ensure_user(pool_id, email, group)
        lines.append(f"{email}  {pw}  ({group or 'customer'})")

    with open("demo-accounts.local.txt", "w") as f:
        f.write("\n".join(lines) + "\n")

    print("COGNITO_USER_POOL_ID=" + pool_id)
    print("COGNITO_CLIENT_ID=" + client_id)
    print("demo passwords written to demo-accounts.local.txt")


if __name__ == "__main__":
    main()
