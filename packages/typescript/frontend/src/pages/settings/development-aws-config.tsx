'use client'

import React from 'react';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import AWSConfigManager from '@/components/AWSConfigManager';

const AWSConfigPage: React.FC = () => {
  return (
    <div className="flex flex-col gap-4">
      <SettingsPageHeader
        title="AWS setup"
        subtitle="Credentials for Textract, Bedrock and Amazon SES, and the S3 bucket Textract stages files in."
      />
      <AWSConfigManager />
    </div>
  );
};

export default AWSConfigPage;