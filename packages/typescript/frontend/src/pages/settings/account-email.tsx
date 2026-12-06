'use client'

import React from 'react';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import EmailSettingsManager from '@/components/EmailSettingsManager';

const EmailSettingsPage: React.FC = () => {
  return (
    <div className="flex flex-col gap-4">
      <SettingsPageHeader
        title="Email"
        subtitle="How invitation and verification emails are sent: SMTP, Amazon SES, or not at all."
      />
      <EmailSettingsManager />
    </div>
  );
};

export default EmailSettingsPage;
