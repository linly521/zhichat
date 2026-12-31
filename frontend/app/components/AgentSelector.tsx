import React from 'react';
import { Select } from 'antd';

interface AgentSelectorProps {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

const AgentSelector: React.FC<AgentSelectorProps> = ({ value, onChange, disabled }) => {
  return (
    <Select
      value={value}
      className="ml-2 mr-5 w-36"
      onChange={onChange}
      disabled={disabled}
      options={[{ value: "oa-assistant", label: "办公助手" }, { value: "multi-agent-supervisor", label: "多智能体协作" }]}
    />
  );
};

export default AgentSelector;
