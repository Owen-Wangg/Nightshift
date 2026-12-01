# Builds the agent image on an arm64 CodeBuild machine, pushes it to ECR, and
# updates the AgentCore runtime. Nothing is compiled on your machine.
#
# The first run creates the CodeBuild project and its IAM role. The role can
# only read the build source from the agent bucket, push to the agent's ECR
# repository, and write its own logs.
#
# Usage (from the repo root or kiro/):
#   $env:AWS_PROFILE = "<PROFILE>"
#   .\kiro\build-and-deploy.ps1              # build, push, deploy
#   .\kiro\build-and-deploy.ps1 -SkipDeploy  # build and push only
#
# Reads infra.config (INFRA_REGION, INFRA_ACCOUNT_ID, INFRA_BUCKET, optional
# CODEBUILD_PROJECT) and kiro/agent.config (ECR_REPO).
param(
    [switch]$SkipDeploy,
    [int]$TimeoutMinutes = 30
)
$ErrorActionPreference = "Stop"
$kiroDir = $PSScriptRoot
$repoRoot = Split-Path $kiroDir -Parent

function Read-DotConfig([string]$Path) {
    $values = @{}
    if (Test-Path $Path) {
        foreach ($line in Get-Content $Path) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$' -and $line -notmatch '^\s*#') {
                $values[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'")
            }
        }
    }
    return $values
}

function Invoke-Aws {
    $output = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed" }
    return $output
}

# Runs an aws command that may fail (existence checks). Windows PowerShell 5.1 turns
# native stderr into terminating errors when ErrorActionPreference is Stop.
function Test-Aws {
    $ErrorActionPreference = "Continue"
    $output = & aws @args 2>$null
    return [pscustomobject]@{ Ok = ($LASTEXITCODE -eq 0); Output = $output }
}

$infra = Read-DotConfig (Join-Path $repoRoot "infra.config")
$agent = Read-DotConfig (Join-Path $kiroDir "agent.config")
foreach ($key in "INFRA_REGION", "INFRA_ACCOUNT_ID", "INFRA_BUCKET") {
    if (-not $infra[$key] -or $infra[$key] -like "<*>") { throw "Set $key in infra.config first (README step 2)." }
}
$region = $infra["INFRA_REGION"]
$account = $infra["INFRA_ACCOUNT_ID"]
$bucket = $infra["INFRA_BUCKET"]
$ecrRepo = if ($agent["ECR_REPO"]) { $agent["ECR_REPO"] } else { "coding-agents-kiro" }
$project = if ($infra["CODEBUILD_PROJECT"]) { $infra["CODEBUILD_PROJECT"] } else { "$ecrRepo-image" }
$roleName = "$project-codebuild-role"
$logGroup = "/aws/codebuild/$project"
$sourceKey = "build/kiro.zip"
$registry = "$account.dkr.ecr.$region.amazonaws.com"

# ---------------------------------------------------------------- one-time setup
$existing = (Test-Aws codebuild batch-get-projects --names $project --region $region --query "projects[0].name" --output text).Output
if ($existing -ne $project) {
    Write-Host "Creating CodeBuild project $project (first run only)..."
    $tmp = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) "kiro-cb-$([guid]::NewGuid())")
    try {
        $trust = @{ Version = "2012-10-17"; Statement = @(@{
            Effect = "Allow"; Principal = @{ Service = "codebuild.amazonaws.com" }; Action = "sts:AssumeRole"
            Condition = @{ StringEquals = @{ "aws:SourceAccount" = $account } } }) } | ConvertTo-Json -Depth 6
        $policy = @{ Version = "2012-10-17"; Statement = @(
            @{ Sid = "Logs"; Effect = "Allow"; Action = @("logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents")
               Resource = "arn:aws:logs:${region}:${account}:log-group:${logGroup}*" },
            @{ Sid = "Source"; Effect = "Allow"; Action = @("s3:GetObject", "s3:GetObjectVersion")
               Resource = "arn:aws:s3:::$bucket/build/*" },
            @{ Sid = "EcrAuth"; Effect = "Allow"; Action = "ecr:GetAuthorizationToken"; Resource = "*" },
            @{ Sid = "EcrPush"; Effect = "Allow"
               Action = @("ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
                          "ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:PutImage")
               Resource = "arn:aws:ecr:${region}:${account}:repository/$ecrRepo" }) } | ConvertTo-Json -Depth 6
        [IO.File]::WriteAllText("$tmp\trust.json", $trust)
        [IO.File]::WriteAllText("$tmp\policy.json", $policy)
        if (-not (Test-Aws iam get-role --role-name $roleName --query Role.Arn --output text).Ok) {
            Invoke-Aws iam create-role --role-name $roleName --assume-role-policy-document "file://$tmp\trust.json" `
                --tags Key=Project,Value=coding-agents --output text --query Role.Arn | Out-Null
            Start-Sleep 10  # IAM propagation
        }
        Invoke-Aws iam put-role-policy --role-name $roleName --policy-name codebuild-image-build `
            --policy-document "file://$tmp\policy.json" | Out-Null

        Test-Aws logs create-log-group --log-group-name $logGroup --region $region --tags Project=coding-agents | Out-Null
        Invoke-Aws logs put-retention-policy --log-group-name $logGroup --retention-in-days 30 --region $region | Out-Null

        $buildspec = @'
version: 0.2
phases:
  pre_build:
    commands:
      - aws ecr get-login-password --region $AWS_REGION | docker login --username AWS --password-stdin $ECR_REGISTRY
  build:
    commands:
      - docker build --platform linux/arm64 --build-arg GIT_USER_NAME="$GIT_USER_NAME" --build-arg GIT_USER_EMAIL="$GIT_USER_EMAIL" -t $ECR_REGISTRY/$ECR_REPO:latest -t $ECR_REGISTRY/$ECR_REPO:build-$CODEBUILD_BUILD_NUMBER -f Dockerfile .
  post_build:
    commands:
      - docker push $ECR_REGISTRY/$ECR_REPO:build-$CODEBUILD_BUILD_NUMBER
      - docker push $ECR_REGISTRY/$ECR_REPO:latest
'@
        $definition = @{
            name = $project
            description = "Builds the Kiro AgentCore arm64 image and pushes it to ECR"
            source = @{ type = "S3"; location = "$bucket/$sourceKey"; buildspec = $buildspec }
            artifacts = @{ type = "NO_ARTIFACTS" }
            environment = @{
                type = "ARM_CONTAINER"; image = "aws/codebuild/amazonlinux-aarch64-standard:3.0"
                computeType = "BUILD_GENERAL1_SMALL"; privilegedMode = $true
                environmentVariables = @(
                    @{ name = "ECR_REGISTRY"; value = $registry },
                    @{ name = "ECR_REPO"; value = $ecrRepo },
                    @{ name = "GIT_USER_NAME"; value = "Agent" },
                    @{ name = "GIT_USER_EMAIL"; value = "agent@example.com" })
            }
            serviceRole = "arn:aws:iam::${account}:role/$roleName"
            timeoutInMinutes = $TimeoutMinutes
            logsConfig = @{ cloudWatchLogs = @{ status = "ENABLED"; groupName = $logGroup } }
            tags = @(@{ key = "Project"; value = "coding-agents" })
        } | ConvertTo-Json -Depth 8
        [IO.File]::WriteAllText("$tmp\project.json", $definition)
        Invoke-Aws codebuild create-project --cli-input-json "file://$tmp\project.json" --region $region --output text --query project.arn
    } finally {
        Remove-Item $tmp -Recurse -Force
    }
}

# ---------------------------------------------------------------- build
$zip = Join-Path ([IO.Path]::GetTempPath()) "kiro-build-$([guid]::NewGuid()).zip"
Push-Location $kiroDir
try {
    tar -a -c -f $zip Dockerfile run.sh job.sh git-credential-tokenvault healthcheck.py steering
    if ($LASTEXITCODE -ne 0) { throw "Packaging the build source failed." }
} finally { Pop-Location }
Write-Host "Uploading build source..."
Invoke-Aws s3 cp $zip "s3://$bucket/$sourceKey" --region $region --only-show-errors | Out-Null
Remove-Item $zip

# Commits made by the agent use your local git identity.
$gitName = (git config user.name); if (-not $gitName) { $gitName = "Agent" }
$gitEmail = (git config user.email); if (-not $gitEmail) { $gitEmail = "agent@example.com" }
# Passed as a JSON file: PowerShell 5 and 7 quote JSON arguments to native commands differently.
$request = Join-Path ([IO.Path]::GetTempPath()) "kiro-start-build-$([guid]::NewGuid()).json"
[IO.File]::WriteAllText($request, (@{
    projectName = $project
    environmentVariablesOverride = @(
        @{ name = "GIT_USER_NAME"; value = $gitName; type = "PLAINTEXT" },
        @{ name = "GIT_USER_EMAIL"; value = $gitEmail; type = "PLAINTEXT" })
} | ConvertTo-Json -Depth 5))
try {
    $buildId = Invoke-Aws codebuild start-build --cli-input-json "file://$request" --region $region --query build.id --output text
} finally { Remove-Item $request }
Write-Host "Building on CodeBuild ($buildId)..."

$deadline = (Get-Date).AddMinutes($TimeoutMinutes + 5)
do {
    Start-Sleep 15
    $status = Invoke-Aws codebuild batch-get-builds --ids $buildId --region $region --query "builds[0].[buildStatus,currentPhase]" --output text
    Write-Host "  $status"
} while ($status -match "^IN_PROGRESS" -and (Get-Date) -lt $deadline)

if ($status -notmatch "^SUCCEEDED") {
    $stream = Invoke-Aws codebuild batch-get-builds --ids $buildId --region $region --query "builds[0].logs.streamName" --output text
    Write-Host "Build did not succeed. Last log lines:"
    & aws logs get-log-events --log-group-name $logGroup --log-stream-name $stream --region $region `
        --query "events[-25:].message" --output text
    exit 1
}
Write-Host "Image pushed to $registry/${ecrRepo}:latest"

# ---------------------------------------------------------------- deploy
if (-not $SkipDeploy) {
    Push-Location $kiroDir
    try {
        $env:AWS_REGION = $region
        python deploy.py
        if ($LASTEXITCODE -ne 0) { throw "deploy.py failed." }
    } finally { Pop-Location }
}
