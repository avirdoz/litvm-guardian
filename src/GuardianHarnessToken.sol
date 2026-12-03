// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @title LitVM Guardian Harness Token
/// @notice Value-free controlled fixture. Exists only to make Guardian states
///         I1 (HOLDS), I2 (VIOLATED) and I3 (resolution) reachable on demand.
///         Not production code, not reviewed, testnet only.
contract GuardianHarnessToken {
    string public constant name = "LitVM Guardian Harness Token";
    string public constant symbol = "gHRN";
    uint8 public constant decimals = 18;

    address public immutable controller;

    uint256 private _totalSupply;
    mapping(address => uint256) private _balances;

    event Transfer(address indexed from, address indexed to, uint256 value);

    modifier onlyController() {
        require(msg.sender == controller, "not controller");
        _;
    }

    constructor() {
        controller = msg.sender;
    }

    function totalSupply() public view returns (uint256) {
        return _totalSupply;
    }

    function balanceOf(address account) public view returns (uint256) {
        return _balances[account];
    }

    function mint(address to, uint256 amount) external onlyController {
        require(to != address(0), "mint to zero");
        _totalSupply += amount;
        _balances[to] += amount;
        emit Transfer(address(0), to, amount);
    }

    function burn(address from, uint256 amount) external onlyController {
        require(_balances[from] >= amount, "burn exceeds balance");
        _balances[from] -= amount;
        _totalSupply -= amount;
        emit Transfer(from, address(0), amount);
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        require(to != address(0), "transfer to zero");
        uint256 fromBalance = _balances[msg.sender];
        require(fromBalance >= amount, "transfer exceeds balance");
        unchecked {
            _balances[msg.sender] = fromBalance - amount;
        }
        _balances[to] += amount;
        emit Transfer(msg.sender, to, amount);
        return true;
    }

    /// @notice Writes the totalSupply slot only. Emits no event and touches no
    ///         balance. Full uint256 domain accepted; last call wins.
    function setUnloggedSupply(uint256 newTotalSupply) external onlyController {
        _totalSupply = newTotalSupply;
    }
}
