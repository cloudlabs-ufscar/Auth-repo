# Horizon publico dos convidados (VM horizon-pub, fora do kolla).
#
# Base: o _9998-kolla-settings.py que o kolla-ansible 2026.1 gera no c4 e o
# _9999-custom-settings.py do deploy-openstack-metal. Diferencas, de proposito:
#   - so o login de convidados (sem "Keystone Credentials" nem "Keycloak SSO");
#   - SECRET_KEY e memcached proprios: sessao separada da do Horizon da VPN;
#   - ALLOWED_HOSTS so com os nomes publicos, cookies so em HTTPS;
#   - sem upload de imagem, sem editar usuario/projeto, horario de Brasilia.
# Ao atualizar o kolla, comparar com o _9998 novo do c4 (ver README).
from django.utils.translation import gettext_lazy as _

DEBUG = False
TEMPLATE_DEBUG = DEBUG
COMPRESS_OFFLINE = True
WEBROOT = '/'
LOCAL_PATH = '/tmp'
TIME_ZONE = 'America/Sao_Paulo'
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# Atras do HAProxy do idp.maas, que termina o TLS.
PUBLIC_HOSTS = ['cumulus.dc.ufscar.br', 'cloudlabs.dc.ufscar.br']
ALLOWED_HOSTS = PUBLIC_HOSTS + ['127.0.0.1', 'localhost']
CSRF_TRUSTED_ORIGINS = ['https://' + h for h in PUBLIC_HOSTS]
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Gerada na VM pelo deploy.yml (nunca no repo).
with open('/etc/openstack-dashboard/secret_key') as _f:
    SECRET_KEY = _f.read().strip()

SESSION_ENGINE = 'django.contrib.sessions.backends.cache'
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.memcached.PyMemcacheCache',
        'LOCATION': ['127.0.0.1:11211'],
        'OPTIONS': {'ignore_exc': True},
    }
}

OPENSTACK_API_VERSIONS = {'identity': 3}
OPENSTACK_KEYSTONE_MULTIDOMAIN_SUPPORT = False
OPENSTACK_HOST = '192.168.200.254'
OPENSTACK_KEYSTONE_URL = 'http://192.168.200.254:5000/v3'
OPENSTACK_KEYSTONE_DEFAULT_ROLE = 'member'
OPENSTACK_ENDPOINT_TYPE = 'internalURL'
POLICY_FILES_PATH = '/etc/openstack-dashboard'

# Login: so convidados. O browser vai pro WEBSSO_KEYSTONE_URL, que o HAProxy
# reescreve pro nome publico; sem Referer o Horizon valida no Keystone interno.
WEBSSO_ENABLED = True
WEBSSO_KEYSTONE_URL = 'http://eno3.c4.os:5000/v3'
WEBSSO_USE_HTTP_REFERER = False
WEBSSO_CHOICES = (
    ('keycloak-convidados_openid', 'Convidados UFSCar'),
)
WEBSSO_IDP_MAPPING = {
    'keycloak-convidados_openid': ('keycloak-convidados', 'openid'),
}
WEBSSO_INITIAL_CHOICE = 'keycloak-convidados_openid'

OPENSTACK_KEYSTONE_BACKEND = {
    'name': 'native',
    'can_edit_user': False,
    'can_edit_group': False,
    'can_edit_project': False,
    'can_edit_domain': False,
    'can_edit_role': False,
}
OPENSTACK_HYPERVISOR_FEATURES = {
    'can_set_mount_point': False,
    'can_set_password': False,
    'requires_keypair': False,
    'enable_quotas': True,
}
OPENSTACK_CINDER_FEATURES = {'enable_backup': False}
OPENSTACK_NEUTRON_NETWORK = {
    'enable_router': True,
    'enable_quotas': True,
    'enable_ipv6': True,
    'enable_distributed_router': False,
    'enable_ha_router': False,
    'enable_fip_topology_check': True,
    'supported_vnic_types': ['*'],
}
# Boot por imagem (disco local) por padrao: o boot por volume demora e estoura a quota.
LAUNCH_INSTANCE_DEFAULTS = {'create_volume': False}
# O Glance ja nega add_image aos convidados; aqui some tambem o botao de upload.
HORIZON_IMAGES_UPLOAD_MODE = 'off'
# Sem o painel "Acesso a API" (enabled/_9990), os links de openrc/clouds.yaml do menu do
# usuario apontam pra uma URL que nao existe e toda pagina da 500. A CLI nao funciona pela
# internet de qualquer forma.
SHOW_OPENRC_FILE = False
SHOW_OPENSTACK_CLOUDS_YAML = False
# Sem login por senha. Tirar a opcao da tela (WEBSSO_CHOICES) nao basta: um POST direto com
# auth_type=credentials ainda vai pro Keystone. So com o plugin de token, que e o do WebSSO,
# o Horizon nem tenta.
AUTHENTICATION_PLUGINS = ['openstack_auth.plugin.token.TokenPlugin']

API_RESULT_LIMIT = 1000
API_RESULT_PAGE_SIZE = 20
DROPDOWN_MAX_ITEMS = 30
REST_API_REQUIRED_SETTINGS = [
    'CREATE_IMAGE_DEFAULTS',
    'DEFAULT_BOOT_SOURCE',
    'ENFORCE_PASSWORD_CHECK',
    'LAUNCH_INSTANCE_DEFAULTS',
    'OPENSTACK_HYPERVISOR_FEATURES',
    'OPENSTACK_IMAGE_FORMATS',
    'OPENSTACK_KEYSTONE_BACKEND',
    'OPENSTACK_KEYSTONE_DEFAULT_DOMAIN',
]

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'op': {'format': '%(asctime)s %(name)s %(levelname)s %(message)s'}},
    'handlers': {
        'console': {'level': 'INFO', 'class': 'logging.StreamHandler', 'formatter': 'op'},
        'null': {'class': 'logging.NullHandler'},
    },
    'loggers': {
        'horizon': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'openstack_dashboard': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'openstack_auth': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'django.request': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
        'django.security': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
        'django.db.backends': {'handlers': ['null'], 'propagate': False},
        'scss': {'handlers': ['null'], 'propagate': False},
    },
}
