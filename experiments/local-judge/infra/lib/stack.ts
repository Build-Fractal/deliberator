import * as path from 'node:path';
import * as cdk from 'aws-cdk-lib';
import * as budgets from 'aws-cdk-lib/aws-budgets';
import * as cw from 'aws-cdk-lib/aws-cloudwatch';
import * as cwa from 'aws-cdk-lib/aws-cloudwatch-actions';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as s3d from 'aws-cdk-lib/aws-s3-deployment';
import * as sns from 'aws-cdk-lib/aws-sns';
import { Construct } from 'constructs';

/**
 * The local-judge experiment, all of it:
 *  - a private bucket (data, scripts, results) that is emptied and deleted with the stack,
 *    and whose objects expire after 21 days in any case;
 *  - with `-c launch=true`, one GPU instance: no inbound ports (SSM only), stops itself when
 *    its queue is done or at the hard limit (watchdog.sh), and a CloudWatch alarm stops it
 *    after an hour of idle CPU in case the box's own watchdog dies;
 *  - a $100/month budget whose action stops the instance at 90% of actual spend.
 * Teardown: `npx cdk destroy` removes everything, the bucket and its data included.
 */
export class LocalJudgeStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: cdk.StackProps) {
    super(scope, id, props);
    const ctx = (k: string) => String(this.node.tryGetContext(k));
    const launch = ctx('launch') === 'true';
    const hardLimitHours = Number(ctx('hardLimitHours'));
    const budgetUsd = Number(ctx('budgetUsd'));

    const bucket = new s3.Bucket(this, 'Data', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: false,
      lifecycleRules: [{ expiration: cdk.Duration.days(21) }],
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });

    const here = path.join(__dirname, '..', '..');
    new s3d.BucketDeployment(this, 'BoxScripts', {
      destinationBucket: bucket,
      destinationKeyPrefix: 'box/',
      sources: [
        s3d.Source.asset(path.join(here, 'box')),
        s3d.Source.asset(path.join(here, 'eval')),
      ],
    });

    new cdk.CfnOutput(this, 'BucketName', { value: bucket.bucketName });

    if (!launch) return;

    const vpc = new ec2.Vpc(this, 'Vpc', {
      maxAzs: 3,
      natGateways: 0,
      subnetConfiguration: [{ name: 'public', subnetType: ec2.SubnetType.PUBLIC }],
    });
    const sg = new ec2.SecurityGroup(this, 'NoInbound', {
      vpc, allowAllOutbound: true, description: 'local-judge: no inbound; SSM and downloads out',
    });

    const role = new iam.Role(this, 'BoxRole', {
      assumedBy: new iam.ServicePrincipal('ec2.amazonaws.com'),
      managedPolicies: [iam.ManagedPolicy.fromAwsManagedPolicyName('AmazonSSMManagedInstanceCore')],
    });
    bucket.grantReadWrite(role);

    const userData = ec2.UserData.forLinux();
    userData.addCommands(
      'set -euo pipefail',
      'mkdir -p /opt/lj/box',
      `printf 'BUCKET=%s\\nREGION=%s\\nHARD_LIMIT_HOURS=%s\\n' ${bucket.bucketName} ${this.region} ${hardLimitHours} > /opt/lj/env`,
      `aws s3 sync --quiet s3://${bucket.bucketName}/box/ /opt/lj/box/ --region ${this.region}`,
      'bash /opt/lj/box/bootstrap.sh',
      // Belt and braces: the first boot ends at the hard limit even if every script fails.
      `shutdown -h +${hardLimitHours * 60 + 15}`,
    );

    const instance = new ec2.Instance(this, 'Box', {
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC, availabilityZones: [ctx('availabilityZone')] },
      securityGroup: sg,
      role,
      instanceType: new ec2.InstanceType(ctx('instanceType')),
      // AWS Deep Learning Base AMI (NVIDIA driver, CUDA, Docker), Ubuntu 22.04, resolved at deploy.
      machineImage: ec2.MachineImage.fromSsmParameter(
        '/aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-ubuntu-22.04/latest/ami-id'),
      blockDevices: [{
        deviceName: '/dev/sda1',
        volume: ec2.BlockDeviceVolume.ebs(200, { volumeType: ec2.EbsDeviceVolumeType.GP3, encrypted: true }),
      }],
      instanceInitiatedShutdownBehavior: ec2.InstanceInitiatedShutdownBehavior.STOP,
      requireImdsv2: true,
      userData,
    });

    // Backstop if the box's own watchdog dies: an hour of near-idle CPU stops the instance.
    new cw.Alarm(this, 'IdleStop', {
      metric: new cw.Metric({
        namespace: 'AWS/EC2', metricName: 'CPUUtilization',
        dimensionsMap: { InstanceId: instance.instanceId },
        period: cdk.Duration.minutes(5), statistic: 'Average',
      }),
      threshold: 2,
      comparisonOperator: cw.ComparisonOperator.LESS_THAN_THRESHOLD,
      evaluationPeriods: 12,
      treatMissingData: cw.TreatMissingData.NOT_BREACHING,
    }).addAlarmAction(new cwa.Ec2Action(cwa.Ec2InstanceAction.STOP));

    // Spending limit: at 90% of the budget (actual spend), AWS Budgets stops the instance.
    const topic = new sns.Topic(this, 'BudgetTopic');
    topic.addToResourcePolicy(new iam.PolicyStatement({
      actions: ['sns:Publish'], resources: [topic.topicArn],
      principals: [new iam.ServicePrincipal('budgets.amazonaws.com')],
    }));
    const budgetName = 'local-judge';
    const budget = new budgets.CfnBudget(this, 'Budget', {
      budget: {
        budgetName, budgetType: 'COST', timeUnit: 'MONTHLY',
        budgetLimit: { amount: budgetUsd, unit: 'USD' },
      },
    });
    const actionRole = new iam.Role(this, 'BudgetActionRole', {
      assumedBy: new iam.ServicePrincipal('budgets.amazonaws.com'),
      managedPolicies: [iam.ManagedPolicy.fromAwsManagedPolicyName(
        'AWSBudgetsActions_RolePolicyForResourceAdministrationWithSSM')],
    });
    const action = new budgets.CfnBudgetsAction(this, 'StopAt90', {
      budgetName,
      actionType: 'RUN_SSM_DOCUMENTS',
      actionThreshold: { type: 'PERCENTAGE', value: 90 },
      notificationType: 'ACTUAL',
      approvalModel: 'AUTOMATIC',
      executionRoleArn: actionRole.roleArn,
      definition: {
        ssmActionDefinition: {
          subtype: 'STOP_EC2_INSTANCES', region: this.region, instanceIds: [instance.instanceId],
        },
      },
      subscribers: [{ type: 'SNS', address: topic.topicArn }],
    });
    action.addResourceDependency(budget);

    new cdk.CfnOutput(this, 'InstanceId', { value: instance.instanceId });
  }
}
