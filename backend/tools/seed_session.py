"""Create a sample interview in the development table, until the Session Manager exists.

    backend/.venv/Scripts/python backend/tools/seed_session.py you@example.com

Sign up on the website first: the interview belongs to that account.
"""
import sys
import time
import uuid

import boto3

STACK, REGION = "interview-realtime-dev", "us-east-1"
MINUTES = 45


def main(email):
    cloud = boto3.client("cloudformation", REGION)
    stack = cloud.describe_stacks(StackName=STACK)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
    table = cloud.describe_stack_resource(StackName=STACK, LogicalResourceId="DevTeamTable")
    table = table["StackResourceDetail"]["PhysicalResourceId"]

    users = boto3.client("cognito-idp", REGION).list_users(
        UserPoolId=outputs["UserPoolId"], Filter=f'email = "{email}"'
    )["Users"]
    if not users:
        sys.exit(f"No account for that email. Sign up first at {outputs['SiteUrl']}")
    if users[0]["UserStatus"] != "CONFIRMED":
        sys.exit("That account still needs the code from the confirmation email.")
    user_id = next(a["Value"] for a in users[0]["Attributes"] if a["Name"] == "sub")

    session_id = str(uuid.uuid4())
    key = {"PK": f"SESSION#{session_id}"}
    with boto3.resource("dynamodb", REGION).Table(table).batch_writer() as batch:
        batch.put_item(Item={
            **key, "SK": "META", "userId": user_id, "status": "ACTIVE", "language": "python",
            "questionId": "sample", "endsAt": int(time.time() * 1000) + MINUTES * 60_000,
            "hintsUsed": 0, "hintLimit": 3,
        })
        batch.put_item(Item={
            **key, "SK": "QUESTION", "questionId": "sample", "title": "Pair with target sum",
            "topic": "Arrays and hashing", "difficulty": "medium",
            "statement": "Given a list of integers and a target, print the two zero-based positions whose values "
                         "add up to the target, in increasing order.\n\n"
                         "The first line has `n` and `target`. The second line has `n` integers.",
            "examples": [{"input": "4 9\n2 7 11 15", "output": "0 1"}],
            "constraints": ["2 ≤ n ≤ 100,000", "Exactly one answer exists"],
        })
    print(f"{outputs['SiteUrl']}/#/session/{session_id}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
