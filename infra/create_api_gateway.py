"""Creates the Amazon API Gateway HTTP API: the single public entry point.

Usage:  python infra/create_api_gateway.py [frontend origin]

- JWT authorizer (Cognito) on protected routes: bad or missing tokens never reach EC2
- every request is forwarded to nginx on EC2 with the secret X-Gateway-Secret header
  and X-Request-Id = API Gateway request id (used for tracing in all logs)
- stage throttling protects the small EC2 instance
- access log in CloudWatch: /ticketing/api-gateway
"""
import json
import sys

import boto3

REGION = "eu-north-1"
NAME = "ticketing-api"

ec2 = boto3.client("ec2", region_name=REGION)
apigw = boto3.client("apigatewayv2", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
logs = boto3.client("logs", region_name=REGION)

env = dict(line.split("=", 1) for line in
           ssm.get_parameter(Name="/ticketing/env", WithDecryption=True)["Parameter"]["Value"].split())
ip = ec2.describe_addresses(Filters=[{"Name": "tag:Name", "Values": ["ticketing-demo"]}])["Addresses"][0]["PublicIp"]
origins = ["http://localhost:5500"] + sys.argv[1:]

# (route, needs login)
ROUTES = [
    ("GET /api/v1/events/search", False),
    ("GET /api/v1/events/{id}", False),          # login is optional here (member price)
    ("GET /api/v1/reviews", False),
    ("POST /api/v1/reviews", True),
    # no "ANY" routes: browser preflight (OPTIONS) must not hit the JWT authorizer
    ("GET /api/v1/organizer/{proxy+}", True),
    ("POST /api/v1/organizer/{proxy+}", True),
    ("PUT /api/v1/organizer/{proxy+}", True),
    ("GET /api/v1/bookings", True),
    ("POST /api/v1/bookings", True),
    ("GET /api/v1/bookings/{proxy+}", True),
    ("POST /api/v1/bookings/{proxy+}", True),
    ("GET /api/v1/notifications", True),
    ("GET /docs/{proxy+}", False),
]

existing = [a for a in apigw.get_apis()["Items"] if a["Name"] == NAME]
cors = {
    "AllowOrigins": origins,
    "AllowMethods": ["GET", "POST", "PUT", "OPTIONS"],
    "AllowHeaders": ["authorization", "content-type", "idempotency-key", "x-request-id"],
    "ExposeHeaders": ["x-cache", "idempotent-replay", "apigw-requestid"],
    "MaxAge": 600,
}
if existing:
    api_id = existing[0]["ApiId"]
    apigw.update_api(ApiId=api_id, CorsConfiguration=cors)
    for r in apigw.get_routes(ApiId=api_id)["Items"]:
        apigw.delete_route(ApiId=api_id, RouteId=r["RouteId"])
    for i in apigw.get_integrations(ApiId=api_id)["Items"]:
        apigw.delete_integration(ApiId=api_id, IntegrationId=i["IntegrationId"])
    for a in apigw.get_authorizers(ApiId=api_id)["Items"]:
        apigw.delete_authorizer(ApiId=api_id, AuthorizerId=a["AuthorizerId"])
else:
    api_id = apigw.create_api(Name=NAME, ProtocolType="HTTP", CorsConfiguration=cors)["ApiId"]

authorizer = apigw.create_authorizer(
    ApiId=api_id, Name="cognito", AuthorizerType="JWT", IdentitySource=["$request.header.Authorization"],
    JwtConfiguration={"Audience": [env["COGNITO_CLIENT_ID"]],
                      "Issuer": f"https://cognito-idp.{REGION}.amazonaws.com/{env['COGNITO_USER_POOL_ID']}"},
)["AuthorizerId"]

integration = apigw.create_integration(
    ApiId=api_id, IntegrationType="HTTP_PROXY", IntegrationMethod="ANY",
    IntegrationUri=f"http://{ip}",
    PayloadFormatVersion="1.0", TimeoutInMillis=15000,
    RequestParameters={
        "overwrite:path": "$request.path",
        "append:header.X-Gateway-Secret": env["GATEWAY_SECRET"],
        "overwrite:header.X-Request-Id": "$context.requestId",
    },
)["IntegrationId"]

for route, protected in ROUTES:
    args = {"ApiId": api_id, "RouteKey": route, "Target": f"integrations/{integration}"}
    if protected:
        args.update(AuthorizationType="JWT", AuthorizerId=authorizer)
    apigw.create_route(**args)

group = "/ticketing/api-gateway"
try:
    logs.create_log_group(logGroupName=group)
except logs.exceptions.ResourceAlreadyExistsException:
    pass
logs.put_retention_policy(logGroupName=group, retentionInDays=14)
log_arn = logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"][0]["arn"].rstrip(":*")
access_format = json.dumps({
    "requestId": "$context.requestId", "ip": "$context.identity.sourceIp", "method": "$context.httpMethod",
    "path": "$context.path", "status": "$context.status", "latencyMs": "$context.responseLatency",
    "integrationLatencyMs": "$context.integrationLatency", "authError": "$context.authorizer.error",
})
stage = dict(ApiId=api_id, StageName="$default", AutoDeploy=True,
             DefaultRouteSettings={"ThrottlingBurstLimit": 200, "ThrottlingRateLimit": 100},
             AccessLogSettings={"DestinationArn": log_arn, "Format": access_format})
try:
    apigw.create_stage(**stage)
except apigw.exceptions.ConflictException:
    apigw.update_stage(**stage)

url = apigw.get_api(ApiId=api_id)["ApiEndpoint"]
print("API_URL=" + url)
print("Swagger:", url + "/docs/events/docs", url + "/docs/bookings/docs", url + "/docs/notifications/docs")
