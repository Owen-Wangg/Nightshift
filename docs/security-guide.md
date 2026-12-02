# kr Security Guide

What the kr CloudFormation templates and client enforce, and what they leave to you.
Templates: `kr/src/kiro_remote/templates/base.yaml` (shared, deployed by
`kr admin deploy-base`) and `developer.yaml` (one per developer, deployed by `kr onboard`).

## Network

![Network Diagram](./media/network-diagram.png)

> Editable source: [`media/network-diagram.drawio`](media/network-diagram.drawio)
## Implemented

**Network (`base.yaml`)**
- Runtimes run in private subnets in two Availability Zones. They have outbound access only,
  through one shared NAT gateway. The security group allows NFS (2049) only from inside the VPC.
- VPC flow logs record rejected traffic, kept for `LogRetentionDays` (default 30).

**Storage (`base.yaml`)**
- The shared bucket is versioned, encrypted with SSE-S3, blocks public access, denies non-TLS
  requests and is retained when the stack is deleted. `exchange/` objects expire after 7 days.

**Per-developer isolation (`developer.yaml`)**
- Each developer has their own runtime, IAM role, Token Vault keys and storage folder.
- The shared S3 Files file system can be mounted only through the developer's own access point
  (`s3files:AccessPointArn` condition on `ClientMount`, `ClientWrite` and `ClientRootAccess`).
  Without it, any role that can mount the file system could read another developer's folder.
- The role can read only its own Token Vault secrets. The secret ARN patterns end in `-????????-??????`
  (Token Vault names secrets `<provider>-<8 characters>-<6 characters>`), so developer `bob` cannot match the
  secrets of developer `bob-kiro`, whose names are longer.
- S3 access is limited to `agents/users/<name>/` and `exchange/<name>/`.
- The runtime role cannot deploy or change AWS resources.

**Setup (`kr onboard`, `kr offboard`)**
- `kr onboard` records the creating login in the `KrIdentity` stack tag and refuses to overwrite a
  stack that another login created. This check runs before any key is stored.
- Keys go from a hidden prompt straight to Token Vault. The GitHub token is checked against the
  GitHub API first. kr never writes keys to disk.
- `kr offboard` reports failed steps, continues with the others, and keeps your local settings
  until everything has worked.

**Jobs**
- Jobs stop after 8 hours. A detached job whose Kiro key can't be fetched fails with exit code 3 instead
  of waiting for a device-flow login that nobody can answer.
- Output markers are random per run, so job output cannot fake a job's exit status.

**Image**
- ECR scans on push. Node.js, AWS CDK, TypeScript, ts-node, uv, Kiro CLI, boto3 and awscurl are pinned in
  `kiro/Dockerfile`; the Kiro CLI installer verifies the package checksum.

## AWS access in the session

The `AwsAccess` parameter of `developer.yaml` (`kr onboard --aws-access`, `kr upgrade --aws-access`) sets what the runtime role may do with AWS.

**Implemented (`kr/src/kiro_remote/templates/developer.yaml`)**
- `none` (default): the role has only what kr needs. `aws` and `cdk` calls that reach AWS fail (checked: `ec2 describe-vpcs` returns `UnauthorizedOperation`).
- `view`: the AWS managed policy `ViewOnlyAccess` is attached, and the inline policy `kr-aws-view-guard` denies `s3:ListBucket` on the shared bucket outside `agents/users/<name>/` and `exchange/<name>/`.
- Checked as allowed with `view`: `ec2 describe-vpcs`, `cloudformation list-stacks`, `s3 ls` (bucket names) and `s3 ls` of the developer's own folder.
- Checked as denied with `view`: listing another developer's folder or the bucket root, `secretsmanager get-secret-value`, `ssm get-parameter`, `logs filter-log-events`, `s3 cp` to another prefix, `ec2 create-security-group`, `iam create-role` and `cloudformation delete-stack`.
- The credentials are the runtime role's, not the developer's SSO login.

**Recommended**
- Keep `none` unless the work needs it.
- `view` exposes resource names and configuration across the whole account, to the agent and to anything it reads. Use it only in accounts where that is acceptable.

## Recommended, not configured by kr

- **Runtime log group retention.** AgentCore creates `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`
  itself, so CloudFormation can't own it. `kr onboard` and `kr upgrade` set 30-day retention once the
  group exists, and `kr doctor` warns if it has none.
- **Outbound traffic is open** (any destination over the NAT gateway), because jobs need GitHub, package
  registries and Kiro. Add a network firewall or proxy if your policy requires an allow-list.
- **GitHub tokens** should be fine-grained, limited to the forks the agent pushes to, with an expiry.
  `kr doctor` warns 14 days before expiry.
- **Bucket encryption** uses SSE-S3. Use a customer-managed KMS key if your data classification needs one.

## Known gaps

These are not fixed yet:

- `kr-remote` and `kr` do not restrict which GitHub repositories a job can reach beyond what the token allows.

## Accepted scanner findings

CI runs Checkov and cfn-lint on kr/src/kiro_remote/templates/ (see .github/workflows/ci.yml). These Checkov
findings on the base stack are skipped for now. They are recommendations, not configured:

| Check | Finding | What to do if your policy needs it |
| --- | --- | --- |
| CKV_AWS_18 | S3 server access logging is off on the shared bucket | Add a logging bucket and LoggingConfiguration |
| CKV_AWS_158 | Flow-log and build log groups use default encryption | Add a KMS key and KmsKeyId |
| CKV_AWS_136 | The ECR repository uses AES256, not a customer KMS key | Set EncryptionConfiguration to KMS |
| CKV_AWS_51 | ECR image tags are mutable | Set ImageTagMutability: IMMUTABLE after checking that nothing re-pushes a tag |

cfn-lint ignores E3006, E3002, W3037 and W3005, because its schema doesn't know the AgentCore runtime and
S3 Files resource types yet. Bandit and Semgrep findings that are false positives carry a # nosec comment with the reason.
