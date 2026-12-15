import { Label } from "@radix-ui/react-dropdown-menu";
import { TrashIcon } from "@radix-ui/react-icons";
import React from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { Filter } from "@/types/spotQuery";

import Connectors from "./Connectors";

type Props = {
  filter: Filter;
  nodeId: number;
  pathString: string;
};

const OPTIONS = [
  {
    value: "=",
    label: "=",
  },
  {
    value: ">",
    label: ">",
  },
  {
    value: "<",
    label: "<",
  },
  {
    value: "~",
    label: "~",
  },
];

const Rule = ({ filter, nodeId, pathString }: Props) => {
  const removeRuleOrGroup = useSpotQueryStore(
    (state) => state.removeRuleOrGroup
  );
  const updateRuleValue = useSpotQueryStore((state) => state.updateRuleValue);

  const handleRemove = (nodeId: number, pathString: string) => {
    removeRuleOrGroup(nodeId, pathString);
  };

  const handleUpdate = (
    nodeId: number,
    pathString: string,
    keyToUpdate: string,
    newValue: string
  ) => {
    updateRuleValue(nodeId, pathString, keyToUpdate, newValue);
  };

  return (
    <div className="flex items-center gap-2 mb-2 connector-container">
      <Connectors />
      <div className="flex items-center gap-2 p-1 bg-white rounded-md">
        <div className="flex items-end gap-2">
          <div className="flex flex-col">
            <Label className="text-xs font-semibold">OSM key</Label>
            <Input
              value={filter.key}
              onChange={(event) =>
                handleUpdate(nodeId, pathString, "key", event.target.value)
              }
            />
          </div>

          <select
            onChange={(event) =>
              handleUpdate(nodeId, pathString, "operator", event.target.value)
            }
            className=" border border-input bg-background text-sm ring-offset-background rounded-sm shadow-sm h-10 p-1"
            value={filter.operator}
          >
            {OPTIONS.map((option, index) => (
              <option key={index} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>

          <div>
            <Label className="text-xs font-semibold">OSM value</Label>
            <div className="flex gap-2 items-center">
              <Input
                value={filter.value}
                onChange={(e) => {
                  handleUpdate(nodeId, pathString, "value", e.target.value);
                }}
              />
              <Button
                onClick={() => handleRemove(nodeId, pathString)}
                variant={"outline"}
                size="fit"
                className="flex justify-center"
                aria-label="Remove this rule"
                title="Remove this rule"
              >
                <TrashIcon />
              </Button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Rule;
