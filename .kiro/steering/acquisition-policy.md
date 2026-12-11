---
inclusion: always
---

# External Policies Reference — BINDING RULE

Before starting any task, writing code, or modifying project files, you MUST read and acknowledge all policy files located under the following directory:

`~/.ai/policies/`

## Mandatory Rules
- **Full Compliance**: Every guideline, convention, and constraint defined in the files within `<path/to/policies/>` is strictly binding and carries the exact same priority as root steering rules.
- **Dynamic Discovery**: Check the directory contents to ensure no newly added policy files are overlooked.
- **Precedence**: In case of ambiguity, more specific domain/module policies located in this path supplement and refine general project rules.
