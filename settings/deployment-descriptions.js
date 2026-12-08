// Labels only. Host values and redaction remain server-controlled.
export const deploymentDescriptions = {
  HOST: ['Network address the host listens on (for example 127.0.0.1 or 0.0.0.0).', '宿主服务监听的网络地址，例如 127.0.0.1 或 0.0.0.0。'],
  PORT: ['Internal HTTP listening port of Electerm Web.', 'Electerm Web 服务内部监听的 HTTP 端口。'],
  BASE_PATH: ['URL prefix for subdirectory deployments; empty means the site root.', '子目录部署的 URL 前缀；留空表示网站根路径。'],
  PUBLIC_ORIGIN: ['Public scheme and domain, including a non-default port if needed; used for origin checks.', '对外访问协议和域名，必要时包含非默认端口，用于校验请求来源。'],
  ENABLE_AUTH: ['Enables host login authentication. Required for managed security settings.', '启用宿主登录认证；使用可视化安全配置必须开启。'],
  DISABLE_LOCAL_TERMINAL: ['Disables the host-local terminal feature when enabled.', '启用后禁止通过网页使用宿主本地终端。'],
  PLUS_LOGIN_IP_SOURCE: ['Selects the trusted client-IP source for the whitelist and login protection.', '选择白名单及登录防护所使用的可信客户端 IP 来源。'],
  SERVER_PASS: ['Host administrator login password. Hidden by default; view after password verification.', '宿主管理员登录密码，默认隐藏，验证密码后可查看。'],
  SERVER_USER: ['Optional host account parameter; hidden by default.', '宿主可选账号参数，默认隐藏。'],
  DB_PATH: ['Host database and application data directory. The path is hidden by default.', '宿主数据库及应用数据目录，实际路径默认隐藏。'],
  CAPTCHA_SETTINGS_DIR: ['Private persistent security database and encryption-key directory. Back up together.', '独立扩展的私有持久化安全数据库与加密密钥目录，应整体备份。'],
  PLUS_TRUSTED_PROXY_IPS: ['Trusted proxy addresses or CIDR ranges for validated forwarded IPs.', '可信反向代理的 IP 地址或 CIDR 网段，用于校验转发的客户端 IP。'],
  TIANAI_URL: ['Optional external Tianai verification service address. Hidden by default; leave unset for the managed runtime.', '可选外部天爱服务地址，原值默认隐藏；未设置时使用内置运行环境。'],
  TIANAI_TOKEN: ['Shared authentication token for the external Tianai service. Hidden by default.', '外部天爱服务的共享认证令牌，默认隐藏。']
}
