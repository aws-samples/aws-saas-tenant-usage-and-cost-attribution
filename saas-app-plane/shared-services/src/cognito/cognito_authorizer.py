from abstract_classes.idp_authorizer_abstract_class import IdpAuthorizerAbstractClass
import json
import boto3
import time
from jose import jwk, jwt
from jose.utils import base64url_decode
import urllib.request
from aws_lambda_powertools import Logger

logger = Logger()

region = boto3.session.Session().region_name


class CognitoAuthorizer(IdpAuthorizerAbstractClass):
    def validateJWT(self, event):

        input_details = event

        token = input_details['jwtToken']
        idp_details = input_details['idpDetails']
        user_pool_id = idp_details['details']['userPoolId']
        app_client_id = idp_details['details']['appClientId']

        keys_url = 'https://cognito-idp.{}.amazonaws.com/{}/.well-known/jwks.json'.format(
            region, user_pool_id)
        # A timeout is required here rather than optional. This runs on the authorizer's
        # request path and the JWKS is fetched on every invocation -- there is no cache --
        # so without one a slow or unreachable endpoint leaves the socket blocked until the
        # Lambda itself times out, and API Gateway then returns 500 for every request
        # instead of a clean deny. urlopen's default is no timeout at all.
        with urllib.request.urlopen(keys_url, timeout=5) as f:
            response = f.read()
        keys = json.loads(response.decode('utf-8'))['keys']

        response = self.__validateCognitoJWT(token, app_client_id, keys)

        return response

    def __validateCognitoJWT(self, token, app_client_id, keys):
        # get the kid from the headers prior to verification
        headers = jwt.get_unverified_headers(token)
        kid = headers['kid']
        # search for the kid in the downloaded public keys
        key_index = -1
        for i in range(len(keys)):
            if kid == keys[i]['kid']:
                key_index = i
                break
        if key_index == -1:
            logger.info('Public key not found in jwks.json')
            return False
        # construct the public key
        public_key = jwk.construct(keys[key_index])
        # get the last two sections of the token,
        # message and signature (encoded in base64)
        message, encoded_signature = str(token).rsplit('.', 1)
        # decode the signature
        decoded_signature = base64url_decode(encoded_signature.encode('utf-8'))
        # verify the signature
        if not public_key.verify(message.encode("utf8"), decoded_signature):
            logger.info('Signature verification failed')
            return False
        logger.info('Signature successfully verified')
        # since we passed the verification, we can now safely
        # use the unverified claims
        claims = jwt.get_unverified_claims(token)
        # additionally we can verify the token expiration
        if time.time() > claims['exp']:
            logger.info('Token is expired')
            return False
        # and the Audience  (use claims['client_id'] if verifying an access token)
        if claims['aud'] != app_client_id:
            logger.info('Token was not issued for this audience')
            return False
        # Do not log the claims. This previously wrote the whole decoded claim set at INFO,
        # which carries the signed-in user's email address and their Cognito subject, so
        # every authorized request copied a user identifier into CloudWatch -- retained
        # there and readable by anyone with log access. Record only that validation
        # succeeded; the caller already receives the claims it needs as the return value.
        # app_client_id is not sensitive: it is published in the frontend configuration.
        logger.info('Token validated for audience %s', app_client_id)
        return claims
