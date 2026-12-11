import * as cdk from 'aws-cdk-lib';
import { LocalJudgeStack } from '../lib/stack';

const app = new cdk.App();
// Build Fractal's own account only (profile `fractal`). Never a client account.
new LocalJudgeStack(app, 'LocalJudge', {
  env: { account: '372951851505', region: 'us-east-2' },
  description: 'local-judge experiment: GPU box + private bucket (deliberator exp/local-judge)',
  tags: { project: 'local-judge', owner: 'tooling' },
});
